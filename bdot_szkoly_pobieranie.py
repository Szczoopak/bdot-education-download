import os
import io
import requests
import zipfile
import pandas as pd
import geopandas as gpd
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
import warnings

# Wyłączamy ostrzeżenia GeoPandas dla czystości logów
warnings.filterwarnings("ignore")

def pobierz_powiaty_z_wfs(wfs_url, bbox_2180=None):
    """
    Odpytuje WFS i zwraca słownik w formacie {url_paczki: nazwa_powiatu}.
    Jeśli bbox_2180 nie jest podany, pobiera dane dla całej Polski.
    """
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "ms:BDOT10k_powiaty"
    }
    
    if bbox_2180:
        minx, miny, maxx, maxy = bbox_2180
        params["bbox"] = f"{miny},{minx},{maxy},{maxx},EPSG:2180"
        print("Odpytywanie bazy WFS dla wybranego obszaru testowego...")
    else:
        print("Odpytywanie bazy WFS o listę WSZYSTKICH powiatów w Polsce...")
        
    response = requests.get(wfs_url, params=params)
    
    if response.status_code != 200:
        print(f"Błąd połączenia z WFS GUGiK. Kod: {response.status_code}")
        return {}
        
    try:
        it = ET.iterparse(io.BytesIO(response.content))
        for _, el in it:
            _, _, el.tag = el.tag.rpartition('}') 
        root = it.root
    except ET.ParseError:
        print("Błąd parsowania XML zwróconego przez serwer.")
        return {}

    baza_powiatow = {}
    for member in root.findall('.//member'):
        url_elem = member.find('.//URL_GML')
        if url_elem is not None and url_elem.text:
            url = url_elem.text
            
            # Dynamiczne poszukiwanie nazwy powiatu wewnątrz struktury XML
            nazwa_powiatu = None
            for child in member.iter():
                if 'nazwa' in child.tag.lower() and child.text:
                    nazwa_powiatu = child.text.strip()
                    break
            
            # Rezerwowy fallback, gdyby serwer nie podał nazwy
            if not nazwa_powiatu:
                nazwa_powiatu = url.split('/')[-1].replace('.zip', '')
            
            # Czyszczenie nazwy z potencjalnych znaków zabronionych w systemach operacyjnych
            for znak in ['\\', '/', ':', '*', '?', '"', '<', '>', '|']:
                nazwa_powiatu = nazwa_powiatu.replace(znak, '')
                
            baza_powiatow[url] = nazwa_powiatu
            
    print(f" >>> Pomyślnie zmapowano {len(baza_powiatow)} powiatów do przetworzenia.")
    return baza_powiatow

def czy_to_placowka_edukacyjna(wartosc):
    """Weryfikuje typ obiektu pod kątem starego i nowego schematu BDOT10k."""
    if pd.isna(wartosc):
        return False
    val = str(wartosc).strip().lower()
    
    # Nowy schemat (tekstowy)
    frazy = ['szkoła', 'przedszkole', 'żłobek', 'uczelnia', 'uniwersytet']
    if any(f in val for f in frazy):
        return True
        
    # Stary schemat (kodowy)
    kody = ['kuos02', 'kuos03', 'kuos04', 'kuoz03']
    if val in kody:
        return True
        
    return False

def przetwarzaj_paczke_powiatu(url, nazwa_powiatu, output_dir):
    """Pobiera archiwum ZIP, ekstrahuje punkty szkół i zapisuje jako nazwa_powiatu.gpkg"""
    # Unikalny identyfikator techniczny paczki (np. 1465_GML) do nazw plików tymczasowych
    id_techniczne = url.split('/')[-1].replace('.zip', '')
    
    try:
        response = requests.get(url, timeout=180)
        response.raise_for_status()
        
        gdfs = []
        
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            for file_info in z.infolist():
                nazwa_pliku = file_info.filename.upper()
                
                # Interesuje nas owiata (KUOS) oraz opieka społeczna (KUOZ - dla żłobków)
                if ("KUOS" in nazwa_pliku or "KUOZ" in nazwa_pliku) and \
                   (nazwa_pliku.endswith(".GML") or nazwa_pliku.endswith(".XML")):
                    
                    czysta_nazwa = os.path.basename(file_info.filename)
                    temp_path = os.path.join(output_dir, f"temp_{id_techniczne}_{czysta_nazwa}")
                    
                    with open(temp_path, "wb") as f_out:
                        f_out.write(z.read(file_info.filename))
                    
                    try:
                        gdf = gpd.read_file(temp_path)
                        if not gdf.empty:
                            kolumna_filtru = None
                            for col in gdf.columns:
                                if col.lower() in ['rodzaj', 'x_kod']:
                                    kolumna_filtru = col
                                    break
                            
                            if kolumna_filtru:
                                maska = gdf[kolumna_filtru].apply(czy_to_placowka_edukacyjna)
                                odfiltrowane = gdf[maska].copy()
                                
                                if not odfiltrowane.empty:
                                    # Wyznaczenie punktów (centroidów) z poligonów dla ArcGIS
                                    odfiltrowane['geometry'] = odfiltrowane.geometry.centroid
                                    gdfs.append(odfiltrowane)
                    except Exception as e:
                        print(f"[{nazwa_powiatu}] Błąd odczytu GML ({czysta_nazwa}): {e}")
                    finally:
                        # 1. Usuwamy podstawowy plik tymczasowy (GML/XML)
                        if os.path.exists(temp_path):
                            os.remove(temp_path)
                        
                        # 2. Usuwamy pliki .gfs wygenerowane przez silnik GIS
                        sciezka_bez_rozszerzenia = os.path.splitext(temp_path)[0]
                        mozliwe_pliki_gfs = [
                            temp_path + ".gfs", 
                            sciezka_bez_rozszerzenia + ".gfs"
                        ]
                        for gfs_path in mozliwe_pliki_gfs:
                            if os.path.exists(gfs_path):
                                os.remove(gfs_path)
                            
        if gdfs:
            punkty = pd.concat(gdfs, ignore_index=True)
            gdf_punkty = gpd.GeoDataFrame(punkty, geometry='geometry')
            
            if gdf_punkty.crs is None:
                gdf_punkty.set_crs(epsg=2180, inplace=True)
                
            out_file = os.path.join(output_dir, f"{nazwa_powiatu}.gpkg")
            gdf_punkty.to_file(out_file, driver="GPKG")
            print(f" -> [{nazwa_powiatu}] SUKCES: Zapisano {len(gdf_punkty)} placówek.")
        else:
            print(f" -> [{nazwa_powiatu}] Brak szukanych placówek na tym obszarze.")
            
    except Exception as e:
        print(f" -> [BŁĄD] Nie udało się przetworzyć powiatu {nazwa_powiatu}: {e}")

def main():
    wfs_url = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/BDOT/WFS/PobieranieBDOT10k"
    output_dir = "edukacja"
    
    os.makedirs(output_dir, exist_ok=True)
    
    # --- FILTR TESTOWY (Warszawa) ---
    # Jeśli chcesz pobrać TYLKO Warszawę do testu, odkomentuj poniższe dwie linijki:
    # bbox_testowy = (635000, 485000, 637000, 487000)
    # powiaty_slownik = pobierz_powiaty_z_wfs(wfs_url, bbox_2180=bbox_testowy)
    
    # --- WERSJA PRODUKCYJNA (CAŁA POLSKA) ---
    # Pobiera wszystkie 380 powiatów. Jeśli wyżej odkomentowałeś test, zakomentuj linię poniżej:
    powiaty_slownik = pobierz_powiaty_z_wfs(wfs_url, bbox_2180=None)
    
    if not powiaty_slownik:
        print("Nie udało się pobrać listy powiatów. Przerywam działanie.")
        return
        
    print("\nRozpoczynam pobieranie wielowątkowe (maksymalnie 4 połączenia jednocześnie)...")
    
    # Wykorzystujemy 4 wątki, aby pobieranie szło sprawnie, ale nie przeciążyło łącza ani GUGiK-u
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(przetwarzaj_paczke_powiatu, url, nazwa, output_dir) 
            for url, nazwa in powiaty_slownik.items()
        ]
        
        for future in as_completed(futures):
            if future.exception() is not None:
                print(f"Wystąpił nieoczekiwany błąd w wątku: {future.exception()}")
                
    print(f"\nZakończono przetwarzanie! Sprawdź katalog '{output_dir}'.")

if __name__ == "__main__":
    main()