import os
import io
import requests
import zipfile
import pandas as pd
import geopandas as gpd
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
import warnings

warnings.filterwarnings("ignore")

def pobierz_powiaty_z_wfs(wfs_url, bbox_2180=None):
    """Odpytuje WFS i zwraca słownik {url_paczki: nazwa_powiatu}."""
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "ms:BDOT10k_powiaty"
    }
    if bbox_2180:
        minx, miny, maxx, maxy = bbox_2180
        params["bbox"] = f"{miny},{minx},{maxy},{maxx},EPSG:2180"
    
    print("Odpytywanie bazy WFS o listę powiatów...")
    response = requests.get(wfs_url, params=params)
    if response.status_code != 200:
        return {}
        
    try:
        it = ET.iterparse(io.BytesIO(response.content))
        for _, el in it:
            _, _, el.tag = el.tag.rpartition('}') 
        root = it.root
    except ET.ParseError:
        return {}

    baza_powiatow = {}
    for member in root.findall('.//member'):
        url_elem = member.find('.//URL_GML')
        if url_elem is not None and url_elem.text:
            url = url_elem.text
            nazwa_powiatu = None
            for child in member.iter():
                if 'nazwa' in child.tag.lower() and child.text:
                    nazwa_powiatu = child.text.strip()
                    break
            if not nazwa_powiatu:
                nazwa_powiatu = url.split('/')[-1].replace('.zip', '')
            
            for znak in ['\\', '/', ':', '*', '?', '"', '<', '>', '|']:
                nazwa_powiatu = nazwa_powiatu.replace(znak, '')
                
            baza_powiatow[url] = nazwa_powiatu
    return baza_powiatow

def czy_to_placowka_edukacyjna(wartosc):
    if pd.isna(wartosc):
        return False
    val = str(wartosc).strip().lower()
    frazy = ['szkoła', 'przedszkole', 'żłobek', 'uczelnia', 'uniwersytet']
    if any(f in val for f in frazy):
        return True
    return val in ['kuos02', 'kuos03', 'kuos04', 'kuoz03']

def przetwarzaj_paczke_powiatu(url, nazwa_powiatu, output_dir):
    """Pobiera ZIP, filtruje i zwraca status operacji jako tekst."""
    id_techniczne = url.split('/')[-1].replace('.zip', '').replace('_GML', '')
    unikalna_nazwa_pliku = f"{id_techniczne}_{nazwa_powiatu}"
    
    try:
        response = requests.get(url, timeout=180)
        response.raise_for_status()
        gdfs = []
        
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            for file_info in z.infolist():
                nazwa_pliku = file_info.filename.upper()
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
                                    odfiltrowane['geometry'] = odfiltrowane.geometry.centroid
                                    gdfs.append(odfiltrowane)
                    except Exception:
                        # Ciche pomijanie błędów pojedynczych uszkodzonych plików warstw
                        pass
                    finally:
                        if os.path.exists(temp_path):
                            os.remove(temp_path)
                        sciezka_bez_ext = os.path.splitext(temp_path)[0]
                        for gfs_path in [temp_path + ".gfs", sciezka_bez_ext + ".gfs"]:
                            if os.path.exists(gfs_path):
                                os.remove(gfs_path)
                            
        if gdfs:
            punkty = pd.concat(gdfs, ignore_index=True)
            gdf_punkty = gpd.GeoDataFrame(punkty, geometry='geometry')
            if gdf_punkty.crs is None:
                gdf_punkty.set_crs(epsg=2180, inplace=True)
                
            out_file = os.path.join(output_dir, f"{unikalna_nazwa_pliku}.gpkg")
            gdf_punkty.to_file(out_file, driver="GPKG")
            # Zwracamy sukces
            return f"SUKCES: Zapisano {len(gdf_punkty)} placówek -> {unikalna_nazwa_pliku}"
        else:
            return f"INFO: Brak szukanych obiektów -> {unikalna_nazwa_pliku}"
            
    except Exception as e:
        return f"BŁĄD: Nie udało się przetworzyć {unikalna_nazwa_pliku} ({e})"

def main():
    wfs_url = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/BDOT/WFS/PobieranieBDOT10k"
    output_dir = "edukacja"
    os.makedirs(output_dir, exist_ok=True)
    
    powiaty_slownik = pobierz_powiaty_z_wfs(wfs_url)
    if not powiaty_slownik:
        print("Nie udało się pobrać listy powiatów.")
        return
        
    ilosc_wszystkich = len(powiaty_slownik)
    print(f"\nRozpoczynam pobieranie wielowątkowe dla {ilosc_wszystkich} obszarów...")
    
    licznik = 0
    with ThreadPoolExecutor(max_workers=4) as executor:
        # Tworzymy zadania
        futures = {
            executor.submit(przetwarzaj_paczke_powiatu, url, nazwa, output_dir): nazwa 
            for url, nazwa in powiaty_slownik.items()
        }
        
        # Odbieramy zadania w momencie ich ukończenia (asynchronicznie)
        for future in as_completed(futures):
            licznik += 1
            try:
                # Wątek zwraca gotowy tekst statusu
                komunikat_statusu = future.result()
                # Wyświetlamy sformatowany licznik postępu
                print(f"[{licznik}/{ilosc_wszystkich}] {komunikat_statusu}")
            except Exception as e:
                nazwa_powiatu = futures[future]
                print(f"[{licznik}/{ilosc_wszystkich}] BŁĄD KRYTYCZNY wątku dla {nazwa_powiatu}: {e}")
                
    print(f"\nProces skończony! Wszystkie pobrane pliki znajdziesz w katalogu '{output_dir}'.")

if __name__ == "__main__":
    main()