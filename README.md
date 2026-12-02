# TLALOC Data Hub

Plataforma web local para **explorar estaciones climatológicas**, **descargar sus registros diarios** y
**realizar análisis hidrológicos** combinando datos climáticos (SMN/CONAGUA, desde internet) con
información geográfica que usted aporta (DEM, uso de suelo, edafología, límites de cuenca).

Principio rector: **rigor estadístico**. Cada análisis informa qué supuestos hizo, los verifica con pruebas
estadísticas, cuantifica la incertidumbre con intervalos de confianza y permite **descargar un reporte de
validez** (TXT, XLSX o JSON).

## Ejecutar

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python src/app.py
```

Abrir `http://127.0.0.1:5000` (mapa de estaciones y descargas) o `http://127.0.0.1:5000/hidrologia`
(análisis hidrológico).

> Requiere Python 3.11 o superior. Las dependencias geoespaciales (rasterio, geopandas) se instalan como
> ruedas precompiladas en Windows; no necesita GDAL aparte.

Pruebas automáticas:

```powershell
.\.venv\Scripts\python -m pytest tests -q
```

## Cómo funciona

```text
Estación SMN ──► serie diaria (P, Evap, Tmáx, Tmín) ──► módulos climáticos ──┐
                                                                             ├─► diagnóstico estadístico + reporte
Estudio (sus capas: DEM, uso de suelo, suelo, límite) ──► cuenca, CN, P areal ┘
```

1. **Datos climáticos.** El catálogo sale de `data/sources/EstacionesClimatologicas.kmz`. Las series diarias
   se descargan bajo demanda del servicio SMN y se guardan en `data/cache/`.
2. **Datos geográficos.** Usted los carga en un *Estudio*. Se guardan en `data/studies/<id>/` sin modificar
   sus originales. Un DEM en coordenadas geográficas se reproyecta automáticamente a UTM.
3. **Módulos de cálculo** (pestañas de `/hidrologia`): cada uno devuelve resultados + diagnóstico.
4. **Diagnóstico.** Veredicto (*válido*, *con reservas*, *solo intervalos*, *sin pruebas* o *no concluyente*),
   advertencias, supuestos, pruebas (estadístico, p-valor, α, conclusión) e intervalos de confianza.

### Módulos

| Pestaña | Módulo | Qué calcula |
|---|---|---|
| Climatología | Normales | Promedios mensuales de P, evaporación y temperaturas |
| | ETo | Hargreaves-Samani con validación contra evaporación de tanque × Kp |
| | Aridez | Índice UNEP (P/ETo) con IC por bootstrap y De Martonne |
| | SPI | Índice de precipitación estandarizado (escalas 1–48 meses), ajuste gamma por mes |
| | Balance hídrico | Thornthwaite-Mather mensual: ETR, almacenamiento, excedente, déficit |
| Precipitación extrema | Periodos de retorno | Gumbel, GEV, Log-Normal, Log-Pearson III y Normal sobre máximos anuales de 24 h |
| | Curvas IDF | Dick-Peschke, Témez o Bell, con bandas de confianza |
| Escurrimiento | Gasto de diseño | Tormenta de bloques alternos, CN (AMC I/II/III), hidrograma unitario SCS y método racional |
| | Tiempo de concentración | Kirpich, California, Témez, SCS retardo y Giandotti |
| Estudio y geografía | Cuenca | Delimitación con DEM (D8), red de drenaje, cauce principal y morfometría |
| | CN ponderado | Superposición uso de suelo × grupo hidrológico (tabla TR-55 o la suya) |
| | Precipitación areal | Thiessen, IDW y Kriging con validación cruzada |

### Rigor estadístico: qué se verifica

| Aspecto | Pruebas / técnicas |
|---|---|
| Suficiencia de datos | Años completos (≥ 80 % de días válidos), % de nulos, longitud vs. Tr solicitado (alerta si Tr > 2·n) |
| Tendencia | Mann-Kendall (con pendiente de Sen) |
| Homogeneidad | Pettitt (punto de cambio), razón de von Neumann |
| Independencia | Autocorrelación lag-1 (Anderson), rachas de Wald-Wolfowitz |
| Valores atípicos | Grubbs, criterio de Bulletin 17B en log10 |
| Bondad de ajuste | Kolmogorov-Smirnov (Lilliefors) y Anderson-Darling con p-valor por bootstrap paramétrico; AIC, BIC, error estándar de ajuste |
| Incertidumbre | Cuantiles con IC por bootstrap paramétrico; el IC de P24 se propaga al gasto pico |
| SPI | Shapiro-Wilk del SPI y K-S del ajuste gamma por mes |
| ETo | R², RMSE, sesgo vs. evaporación de tanque |
| Interpolación espacial | Validación cruzada *leave-one-out*: RMSE, MAE, sesgo, R², NSE |
| Escurrimiento | Sensibilidad a AMC I/II/III, error de continuidad del hidrograma |

**Cómo leer un resultado:** un p-valor menor que α rechaza la hipótesis nula. En las pruebas de supuestos
(tendencia, independencia, homogeneidad, bondad de ajuste) rechazar significa que el método podría no ser
válido: aparece como *advertencia* y el veredicto pasa a *con reservas*. Los intervalos reflejan solo la
incertidumbre muestral, no errores de medición ni cambios futuros del clima.

## Tutoriales

### 1. Periodos de retorno de precipitación y su reporte de validez

1. Abra `/hidrologia` y escriba una estación (p. ej. `5026 · PRESA COYOTE`).
2. Pestaña **Precipitación extrema → Periodos de retorno**. Deje los valores por defecto y pulse **Calcular**
   (con 200 remuestras puede tardar de 10 a 40 s).
3. Revise la gráfica: puntos observados (posiciones de Weibull), curvas ajustadas y la banda de confianza.
4. Baje al panel **Validez estadística**. Si Pettitt o Mann-Kendall dan *advertencia*, la serie no es
   estacionaria y los periodos de retorno pueden ser engañosos.
5. Pulse **Descargar XLSX** (o TXT/JSON) para obtener las pruebas, hipótesis, p-valores e intervalos.

### 2. Gasto de diseño de una cuenca desde un DEM

1. **Estudio y geografía** → cree un estudio y cargue el DEM (rol *Modelo digital de elevación*, `.tif`).
2. Haga clic en el mapa en el punto de salida y pulse **Delimitar con DEM**. Obtendrá cuenca, red de drenaje,
   cauce principal y morfometría. Compruebe el desplazamiento de la salida y la resolución del DEM
   (se recomiendan ≥ 100 celdas dentro de la cuenca).
3. Cargue *Uso de suelo* y *Edafología* (vectoriales con CRS). Indique el campo de uso y el campo de grupo
   hidrológico (A–D) y pulse **Calcular CN**. Revise las advertencias de clases sin CN.
4. **Escurrimiento → Gasto de diseño**: elija el estudio (toma área, longitud, pendiente y CN), fije Tr y
   pulse **Calcular**. Obtiene hidrograma, pico con banda de confianza y la sensibilidad a la humedad
   antecedente. Elija la estación pluviométrica representativa en la barra superior.

### 3. Sequías con SPI

**Climatología → SPI**, escalas `1,3,6,12`. Se recomiendan ≥ 30 años. Si Shapiro-Wilk del SPI rechaza la
normalidad, el ajuste gamma es dudoso para esa estación.

### 4. Precipitación areal de una cuenca

Con la cuenca ya definida, en **Precipitación areal** elija variable y radio de búsqueda. Se descargan las
estaciones cercanas con ≥ 10 años completos, se calculan los tres métodos y se recomienda el de menor RMSE
en validación cruzada. Con pocas estaciones (< 5) el sistema lo advierte.

## Formatos de capas aceptados

| Rol | Formato |
|---|---|
| DEM | GeoTIFF (`.tif`) con CRS definido |
| Uso de suelo, suelo, límite | Shapefile en `.zip` (con `.shp`, `.dbf`, `.shx`, `.prj`), GeoJSON, GPKG o KML, con CRS definido |

Para usar su propia tabla de CN envíe `tabla_cn` a `POST /api/studies/<id>/cn`
(`{"bosque": {"A": 36, "B": 60, "C": 73, "D": 79}, ...}`). El nombre del uso se compara sin acentos ni mayúsculas.

## Limitaciones conocidas

- El SMN diario no trae datos subdiarios: las curvas IDF se derivan de la lámina de 24 h (factor de
  Hershfield 1.13 y relaciones empíricas); no sustituyen registros pluviográficos.
- Hargreaves-Samani no usa humedad ni viento; la ETo puede desviarse en climas húmedos o ventosos.
- El hidrograma SCS y el método racional pierden validez en cuencas grandes (el sistema advierte > 250 km² y,
  para el racional, > 25 km²).
- La delimitación usa direcciones de flujo D8: la calidad depende de la resolución y calidad del DEM.
- Los análisis son estacionarios; el cambio climático no se considera.

## API

Los módulos se exponen en `/api/hydro/<módulo>/<clave>` (JSON con `resultado` y `diagnostico`) y su reporte en
`/api/hydro/<módulo>/<clave>/report?formato=txt|xlsx|json`. Módulos: `normales`, `eto`, `aridez`, `spi`,
`balance`, `extremos`, `idf`, `diseno`. Los estudios están en `/api/studies`.

## Estructura

```text
src/
  app.py                 Flask: catálogo, descargas y registro de blueprints
  tlaloc/
    series.py            Serie diaria (DataFrame) y calidad de datos
    stats/               Pruebas, distribuciones, diagnósticos y reportes de validez
    hydrology/           climate.py, precipitation.py, runoff.py
    geo/                 layers.py, watershed.py, spatial.py, cn_overlay.py
    studies/             Almacén de estudios (capas y resultados)
    api/                 Blueprints /api/hydro y /api/studies
templates/ static/       Interfaz web (mapa y análisis hidrológico)
tests/                   Pruebas con casos de comportamiento conocido
data/
  sources/               Catálogo y archivo de ejemplo
  cache/                 Series descargadas
  studies/               Estudios del usuario
requirements.txt
```

## Referencias

Mann (1945), Kendall (1975), Pettitt (1979), Anderson (1942), Wald y Wolfowitz (1940), von Neumann (1941),
Grubbs (1969), IACWD Bulletin 17B (1982), Lilliefors (1967), Anderson y Darling (1952),
McKee et al. (1993), Hargreaves y Samani (1985), Allen et al. (1998, FAO-56), Thornthwaite y Mather (1957),
Hershfield (1961), Dick y Peschke (1983), Bell (1969), Témez (1987), USDA-SCS TR-55 (1986), Hawkins et al. (1985).
