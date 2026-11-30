# ⚡ WinCleaner

**WinCleaner** es una herramienta de limpieza para Windows con interfaz gráfica (`tkinter`) diseñada para liberar espacio en disco de forma rápida, segura y sencilla. No necesita dependencias externas.

![Python](https://img.shields.io/badge/Python-3.10+-blue?style=flat-square&logo=python)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-lightgrey?style=flat-square&logo=windows)

---

# ✨ Características

- 🧹 **8 categorías de limpieza** activables una a una, con el tamaño recuperable de cada una
- 🔍 **Análisis previo** (simulación) antes de borrar nada
- 🛡 **Borrado seguro**: archivo a archivo, sin seguir *junctions* ni enlaces simbólicos, respetando archivos recientes
- 📊 **Informe detallado**: cuánto se ha liberado y por qué se omitió cada archivo (en uso, sin permiso, reciente)
- 💾 **Discos**: todas las unidades con modelo, tipo (SSD/HDD), bus (NVMe/SATA/USB) y estado de salud
- 📁 **Explorador de espacio**: qué carpetas ocupan más, con navegación por doble clic
- 🔒 **Elevación a administrador** opcional, también desde un botón dentro de la app
- 🖥 Interfaz oscura nítida en pantallas con escalado (DPI-aware)

---

# ⚙️ ¿Qué limpia exactamente?

| Categoría | Rutas | Notas |
|---|---|---|
| Archivos temporales | `%TEMP%`, `C:\Windows\Temp` | Respeta archivos de las últimas 24 h |
| Papelera de reciclaje | Todas las unidades | |
| Caché de navegadores | Chrome, Edge, Brave, Vivaldi, Firefox | Cierra el navegador antes |
| Volcados y errores | WER, `CrashDumps`, `Minidump`, `LiveKernelReports` | Requiere admin |
| Caché de Windows Update | `C:\Windows\SoftwareDistribution\Download` | Más de 3 días · requiere admin |
| Logs del sistema | `*.log`, `*.etl`… en `C:\Windows\Logs` y `Panther` | Más de 7 días · requiere admin |
| Caché de shaders (GPU) | DirectX, NVIDIA, AMD | Desactivada por defecto |
| Prefetch | `C:\Windows\Prefetch\*.pf` | Desactivada por defecto, no recomendado |

> `C:\Windows\inf` **ya no se limpia**: contiene los controladores del sistema y borrarlo rompe la instalación de dispositivos.

Los archivos **en uso** pertenecen a programas abiertos. Cierra esos programas o reinicia el PC y vuelve a limpiar.

---

# 🚀 Instalación y uso

### Requisitos

- Windows 10 / 11
- Python 3.10 o superior (`tkinter` ya viene incluido)

### Ejecutar

```bash
git clone https://github.com/YassinKamal345/WinCleaner.git
cd WinCleaner
python cleaner.py
```

O haz doble clic en `run.bat`. Usa `--no-elevate` para no preguntar por permisos de administrador al iniciar.

### Crear el `.exe`

```bash
build.bat
```

Genera `dist/WinCleaner.exe` con PyInstaller. El ejecutable pide permisos de administrador al abrirse.

---

# 🔐 Permisos

Sin permisos de administrador, la app limpia lo que pertenece a tu usuario: temporales, navegadores, papelera y shaders. Las categorías marcadas con **ADMIN** necesitan elevación. Puedes concederla al iniciar o con el botón **Ejecutar como admin**.

---

# 📂 Estructura del proyecto

```txt
WinCleaner/
├── cleaner.py
├── run.bat
├── build.bat
├── README.md
└── requirements.txt
```
