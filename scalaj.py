import os
import glob
import pandas as pd
import geopandas as gpd
import warnings

# Wyłączenie ostrzeżeń GeoPandas
warnings.filterwarnings("ignore")

def scal_pliki_bdot(input_dir, output_filename):
    """Wczytuje wszystkie pliki .gpkg z folderu i scala je w jeden zbiorczy plik."""
    
    # Szukamy wszystkich plików z rozszerzeniem .gpkg w wskazanym folderze
    szablon_sciezki = os.path.join(input_dir, "*.gpkg")
    lista_plikow = glob.glob(szablon_sciezki)
    
    if not lista_plikow:
        print(f"Błąd: W folderze '{input_dir}' nie znaleziono żadnych plików .gpkg!")
        return

    print(f"Znaleziono {len(lista_plikow)} plików powiatów. Rozpoczynam wczytywanie...")
    
    lista_gdfs = []
    
    for idx, sciezka_pliku in enumerate(lista_plikow, 1):
        # Wyciągamy samą nazwę powiatu z nazwy pliku (np. "Warszawa" z "edukacja/Warszawa.gpkg")
        nazwa_powiatu = os.path.splitext(os.path.basename(sciezka_pliku))[0]
        
        try:
            gdf = gpd.read_file(sciezka_pliku)
            
            if not gdf.empty:
                # DODATKOWA WARTOŚĆ: dodajemy kolumnę, aby w ArcGIS wiedzieć, jaki to powiat
                gdf['powiat_zrodlowy'] = nazwa_powiatu
                lista_gdfs.append(gdf)
                print(f" [{idx}/{len(lista_plikow)}] Pomyślnie wczytano: {nazwa_powiatu}")
            else:
                print(f" [{idx}/{len(lista_plikow)}] Pominięto (pusty): {nazwa_powiatu}")
                
        except Exception as e:
            print(f" [BŁĄD] Nie udało się wczytać pliku {nazwa_powiatu}: {e}")

    if lista_gdfs:
        print("\nTrwa łączenie wszystkich tabel w jeden obiekt (Pandas Concat)...")
        # Łączenie wszystkich pojedynczych obiektów w jedną dużą tabelę
        skonsolidowana_tabela = pd.concat(lista_gdfs, ignore_index=True)
        
        # Konwersja z powrotem na obiekt przestrzenny GeoDataFrame
        finalny_gdf = gpd.GeoDataFrame(skonsolidowana_tabela, geometry='geometry')
        
        # Upewniamy się, że układ współrzędnych to EPSG:2180 (PUWG 1992)
        if finalny_gdf.crs is None:
            finalny_gdf.set_crs(epsg=2180, inplace=True)
            
        print(f"Zapisywanie zbiorczego pliku: {output_filename}...")
        finalny_gdf.to_file(output_filename, driver="GPKG")
        
        print("-" * 50)
        print(f"SUKCES! Wszystkie dane zostały scalone.")
        print(f"Łączna liczba punktów (szkół/przedszkoli): {len(finalny_gdf)}")
        print(f"Plik wynikowy czeka na Ciebie tutaj: {os.path.abspath(output_filename)}")
        print("-" * 50)
    else:
        print("Nie udało się połączyć danych – brak poprawnych warstw w pamięci.")

if __name__ == "__main__":
    # Nazwa folderu z Twoimi powiatami i nazwa pliku wyjściowego
    katalog_wejsciowy = "edukacja"
    plik_wyjsciowy = "cala_polska_edukacja.gpkg"
    
    scal_pliki_bdot(katalog_wejsciowy, plik_wyjsciowy)