# Зависимости Felinema

Этот файл генерируется из `pyproject.toml`, `uv.lock`, `frontend/package.json` и `frontend/package-lock.json` командой `python scripts/dependency_inventory.py`. Lockfile фиксирует версии; он включает платформенные альтернативы, которые не обязаны быть установлены одновременно.

## Python: прямые зависимости

| Пакет | Ограничение manifest | Версия lock | Роль | Набор |
| --- | --- | --- | --- | --- |
| [fastapi](https://pypi.org/project/fastapi/) | `fastapi>=0.115,<1` | 0.143.0 | HTTP API | base |
| [uvicorn](https://pypi.org/project/uvicorn/) | `uvicorn>=0.34,<1` | 0.54.0 | ASGI server | base |
| [pydantic](https://pypi.org/project/pydantic/) | `pydantic>=2.10,<3` | 2.14.1 | Проверка схем | base |
| [python-multipart](https://pypi.org/project/python-multipart/) | `python-multipart>=0.0.20` | 0.0.32 | Импорт файлов | base |
| [httpx](https://pypi.org/project/httpx/) | `httpx[socks]>=0.28,<1` | 0.28.1 | API, proxy, HTTP/SOCKS | base |
| [requests](https://pypi.org/project/requests/) | `requests>=2.32,<3` | 2.34.2 | HTTP integrations | base |
| [pillow](https://pypi.org/project/pillow/) | `Pillow>=11,<13` | 12.3.0 | Изображения/обложки | base |
| [fonttools](https://pypi.org/project/fonttools/) | `fonttools>=4.55` | 4.66.1 | Шрифты | base |
| [numpy](https://pypi.org/project/numpy/) | `numpy>=2,<3` | 2.4.6, 2.5.4 | Обработка массивов | base |
| [scipy](https://pypi.org/project/scipy/) | `scipy>=1.15,<2` | 1.17.1, 1.18.1 | Аудио/анализ сигналов | base |
| [keyring](https://pypi.org/project/keyring/) | `keyring>=25,<26` | 25.7.0 | Системное хранилище ключей | base |
| [platformdirs](https://pypi.org/project/platformdirs/) | `platformdirs>=4,<5` | 4.13.0 | Пути пользовательских данных | base |
| [tzdata](https://pypi.org/project/tzdata/) | `tzdata` | 2026.5 | Часовые пояса | base |
| [psutil](https://pypi.org/project/psutil/) | `psutil>=6,<8` | 7.2.2 | Жизненный цикл процессов | base |
| [filelock](https://pypi.org/project/filelock/) | `filelock>=3.18,<4` | 3.32.7 | Межпроцессные блокировки | base |
| [google-auth](https://pypi.org/project/google-auth/) | `google-auth>=2,<3` | 2.62.0 | OAuth credentials | base |
| [google-auth-oauthlib](https://pypi.org/project/google-auth-oauthlib/) | `google-auth-oauthlib>=1,<2` | 1.5.0 | YouTube OAuth | base |
| [google-api-python-client](https://pypi.org/project/google-api-python-client/) | `google-api-python-client>=2,<3` | 2.201.0 | YouTube API | base |
| [google-auth-httplib2](https://pypi.org/project/google-auth-httplib2/) | `google-auth-httplib2>=0.2,<1` | 0.4.4 | YouTube transport | base |
| [imageio-ffmpeg](https://pypi.org/project/imageio-ffmpeg/) | `imageio-ffmpeg==0.6.0` | 0.6.0 | Видео local runtime | base |
| [pywebview](https://pypi.org/project/pywebview/) | `pywebview>=5,<7` | 6.2.1 | Нативное окно | base |
| [huggingface-hub](https://pypi.org/project/huggingface-hub/) | `huggingface-hub>=0.34,<1` | 0.36.2 | Явная загрузка моделей с pinned revision | base |
| [qtpy](https://pypi.org/project/qtpy/) | `qtpy>=2,<3; sys_platform == 'linux'` | 2.4.3 | Qt abstraction (Linux) | desktop |
| [pyside6](https://pypi.org/project/pyside6/) | `PySide6==6.8.3; sys_platform == 'linux'` | 6.8.3 | QtWebEngine (Linux) | desktop |
| [pytest](https://pypi.org/project/pytest/) | `pytest==8.4.2` | 8.4.2 | Python tests | dev |
| [pytest-timeout](https://pypi.org/project/pytest-timeout/) | `pytest-timeout>=2,<3` | 2.4.0 | Timeout tests | dev |
| [pyinstaller](https://pypi.org/project/pyinstaller/) | `pyinstaller>=6,<7` | 6.22.3 | Сборка native package | dev |
| [playwright](https://pypi.org/project/playwright/) | `playwright>=1.55,<2` | 1.63.0 | Browser acceptance | dev |
| [faster-whisper](https://pypi.org/project/faster-whisper/) | `faster-whisper>=1.1,<2` | 1.2.1 | Локальное ASR | asr |
| [av](https://pypi.org/project/av/) | `av>=11,<17` | 16.1.0 | Декодирование ASR | asr |
| [opencv-python-headless](https://pypi.org/project/opencv-python-headless/) | `opencv-python-headless>=4.10,<5` | 4.14.0.94 | Tracking/motion diagnostics | vision |

Установка с неизменяемым lock: `uv sync --frozen --extra desktop --extra dev --extra vision --extra asr`. Для минимального экспорта достаточно `uv sync --frozen`; extras добавляются только нужному режиму. ASR extra устанавливает runtime, не веса. LTX runtime изолирован от этой среды и описан в [каталоге моделей](LOCAL_MODELS_RU.md).

## Python: все разрешённые lockfile зависимости

| Пакет | Точные версии |
| --- | --- |
| [altgraph](https://pypi.org/project/altgraph/) | 0.17.5 |
| [annotated-doc](https://pypi.org/project/annotated-doc/) | 0.0.5 |
| [annotated-types](https://pypi.org/project/annotated-types/) | 0.8.0 |
| [anyio](https://pypi.org/project/anyio/) | 4.15.1 |
| [av](https://pypi.org/project/av/) | 16.1.0 |
| [backports-tarfile](https://pypi.org/project/backports-tarfile/) | 1.2.0 |
| [bottle](https://pypi.org/project/bottle/) | 0.13.4 |
| [certifi](https://pypi.org/project/certifi/) | 2026.7.22 |
| [cffi](https://pypi.org/project/cffi/) | 2.1.1 |
| [charset-normalizer](https://pypi.org/project/charset-normalizer/) | 3.5.2 |
| [click](https://pypi.org/project/click/) | 8.5.0 |
| [clr-loader](https://pypi.org/project/clr-loader/) | 0.3.1 |
| [colorama](https://pypi.org/project/colorama/) | 0.4.6 |
| [cryptography](https://pypi.org/project/cryptography/) | 50.0.2 |
| [ctranslate2](https://pypi.org/project/ctranslate2/) | 4.8.3 |
| [fastapi](https://pypi.org/project/fastapi/) | 0.143.0 |
| [faster-whisper](https://pypi.org/project/faster-whisper/) | 1.2.1 |
| [felinema](https://pypi.org/project/felinema/) | 0.8.0 |
| [filelock](https://pypi.org/project/filelock/) | 3.32.7 |
| [flatbuffers](https://pypi.org/project/flatbuffers/) | 25.12.19 |
| [fonttools](https://pypi.org/project/fonttools/) | 4.66.1 |
| [fsspec](https://pypi.org/project/fsspec/) | 2026.9.0 |
| [google-api-core](https://pypi.org/project/google-api-core/) | 2.42.0 |
| [google-api-python-client](https://pypi.org/project/google-api-python-client/) | 2.201.0 |
| [google-auth](https://pypi.org/project/google-auth/) | 2.62.0 |
| [google-auth-httplib2](https://pypi.org/project/google-auth-httplib2/) | 0.4.4 |
| [google-auth-oauthlib](https://pypi.org/project/google-auth-oauthlib/) | 1.5.0 |
| [googleapis-common-protos](https://pypi.org/project/googleapis-common-protos/) | 1.75.5 |
| [greenlet](https://pypi.org/project/greenlet/) | 3.5.6 |
| [h11](https://pypi.org/project/h11/) | 0.16.0 |
| [hf-xet](https://pypi.org/project/hf-xet/) | 1.7.0 |
| [httpcore](https://pypi.org/project/httpcore/) | 1.0.9 |
| [httplib2](https://pypi.org/project/httplib2/) | 0.32.0 |
| [httpx](https://pypi.org/project/httpx/) | 0.28.1 |
| [huggingface-hub](https://pypi.org/project/huggingface-hub/) | 0.36.2 |
| [idna](https://pypi.org/project/idna/) | 3.20 |
| [imageio-ffmpeg](https://pypi.org/project/imageio-ffmpeg/) | 0.6.0 |
| [importlib-metadata](https://pypi.org/project/importlib-metadata/) | 9.0.1 |
| [iniconfig](https://pypi.org/project/iniconfig/) | 2.3.1 |
| [jaraco-classes](https://pypi.org/project/jaraco-classes/) | 3.4.0 |
| [jaraco-context](https://pypi.org/project/jaraco-context/) | 6.1.2 |
| [jaraco-functools](https://pypi.org/project/jaraco-functools/) | 4.6.0 |
| [jeepney](https://pypi.org/project/jeepney/) | 0.9.0 |
| [keyring](https://pypi.org/project/keyring/) | 25.7.0 |
| [macholib](https://pypi.org/project/macholib/) | 1.16.4 |
| [more-itertools](https://pypi.org/project/more-itertools/) | 11.2.0 |
| [numpy](https://pypi.org/project/numpy/) | 2.4.6, 2.5.4 |
| [oauthlib](https://pypi.org/project/oauthlib/) | 4.0.0 |
| [onnxruntime](https://pypi.org/project/onnxruntime/) | 1.31.0 |
| [opencv-python-headless](https://pypi.org/project/opencv-python-headless/) | 4.14.0.94 |
| [opentelemetry-api](https://pypi.org/project/opentelemetry-api/) | 1.45.1 |
| [packaging](https://pypi.org/project/packaging/) | 26.3 |
| [pefile](https://pypi.org/project/pefile/) | 2024.8.26 |
| [pillow](https://pypi.org/project/pillow/) | 12.3.0 |
| [platformdirs](https://pypi.org/project/platformdirs/) | 4.13.0 |
| [playwright](https://pypi.org/project/playwright/) | 1.63.0 |
| [pluggy](https://pypi.org/project/pluggy/) | 1.6.0 |
| [proto-plus](https://pypi.org/project/proto-plus/) | 1.29.0 |
| [protobuf](https://pypi.org/project/protobuf/) | 7.36.2 |
| [proxy-tools](https://pypi.org/project/proxy-tools/) | 0.1.0 |
| [psutil](https://pypi.org/project/psutil/) | 7.2.2 |
| [pyasn1](https://pypi.org/project/pyasn1/) | 0.6.4 |
| [pyasn1-modules](https://pypi.org/project/pyasn1-modules/) | 0.4.2 |
| [pycparser](https://pypi.org/project/pycparser/) | 3.11 |
| [pydantic](https://pypi.org/project/pydantic/) | 2.14.1 |
| [pydantic-core](https://pypi.org/project/pydantic-core/) | 2.50.1 |
| [pyee](https://pypi.org/project/pyee/) | 13.0.1 |
| [pygments](https://pypi.org/project/pygments/) | 2.21.0 |
| [pyinstaller](https://pypi.org/project/pyinstaller/) | 6.22.3 |
| [pyinstaller-hooks-contrib](https://pypi.org/project/pyinstaller-hooks-contrib/) | 2026.8 |
| [pyobjc-core](https://pypi.org/project/pyobjc-core/) | 12.2.2 |
| [pyobjc-framework-cocoa](https://pypi.org/project/pyobjc-framework-cocoa/) | 12.2.2 |
| [pyobjc-framework-quartz](https://pypi.org/project/pyobjc-framework-quartz/) | 12.2.2 |
| [pyobjc-framework-security](https://pypi.org/project/pyobjc-framework-security/) | 12.2.2 |
| [pyobjc-framework-uniformtypeidentifiers](https://pypi.org/project/pyobjc-framework-uniformtypeidentifiers/) | 12.2.2 |
| [pyobjc-framework-webkit](https://pypi.org/project/pyobjc-framework-webkit/) | 12.2.2 |
| [pyparsing](https://pypi.org/project/pyparsing/) | 3.3.3 |
| [pyside6](https://pypi.org/project/pyside6/) | 6.8.3 |
| [pyside6-addons](https://pypi.org/project/pyside6-addons/) | 6.8.3 |
| [pyside6-essentials](https://pypi.org/project/pyside6-essentials/) | 6.8.3 |
| [pytest](https://pypi.org/project/pytest/) | 8.4.2 |
| [pytest-timeout](https://pypi.org/project/pytest-timeout/) | 2.4.0 |
| [python-multipart](https://pypi.org/project/python-multipart/) | 0.0.32 |
| [pythonnet](https://pypi.org/project/pythonnet/) | 3.2.1 |
| [pywebview](https://pypi.org/project/pywebview/) | 6.2.1 |
| [pywin32-ctypes](https://pypi.org/project/pywin32-ctypes/) | 0.2.3 |
| [pyyaml](https://pypi.org/project/pyyaml/) | 6.0.3 |
| [qtpy](https://pypi.org/project/qtpy/) | 2.4.3 |
| [requests](https://pypi.org/project/requests/) | 2.34.2 |
| [requests-oauthlib](https://pypi.org/project/requests-oauthlib/) | 2.0.0 |
| [scipy](https://pypi.org/project/scipy/) | 1.17.1, 1.18.1 |
| [secretstorage](https://pypi.org/project/secretstorage/) | 3.5.0 |
| [setuptools](https://pypi.org/project/setuptools/) | 84.0.0 |
| [shiboken6](https://pypi.org/project/shiboken6/) | 6.8.3 |
| [socksio](https://pypi.org/project/socksio/) | 1.0.0 |
| [starlette](https://pypi.org/project/starlette/) | 1.8.0 |
| [tokenizers](https://pypi.org/project/tokenizers/) | 0.23.3 |
| [tqdm](https://pypi.org/project/tqdm/) | 4.70.1 |
| [typing-extensions](https://pypi.org/project/typing-extensions/) | 4.16.0 |
| [typing-inspection](https://pypi.org/project/typing-inspection/) | 0.4.4 |
| [tzdata](https://pypi.org/project/tzdata/) | 2026.5 |
| [uritemplate](https://pypi.org/project/uritemplate/) | 4.2.0 |
| [urllib3](https://pypi.org/project/urllib3/) | 2.8.0 |
| [uvicorn](https://pypi.org/project/uvicorn/) | 0.54.0 |
| [zipp](https://pypi.org/project/zipp/) | 4.1.1 |

## Frontend

Node.js 22 по CI; в текущем Linux также проверен Node.js 24.19.0. Установка: `cd frontend && npm ci`; проверка TypeScript и production UI: `npm run build`.

| Прямая зависимость | Диапазон | Lock | Набор |
| --- | --- | --- | --- |
| [react](https://www.npmjs.com/package/react) | `19.2.0` | 19.2.0 | dependencies |
| [react-dom](https://www.npmjs.com/package/react-dom) | `19.2.0` | 19.2.0 | dependencies |
| [lucide-react](https://www.npmjs.com/package/lucide-react) | `0.468.0` | 0.468.0 | dependencies |
| [@types/react](https://www.npmjs.com/package/@types/react) | `^19.2.0` | 19.3.0 | devDependencies |
| [@types/react-dom](https://www.npmjs.com/package/@types/react-dom) | `^19.2.0` | 19.3.0 | devDependencies |
| [@vitejs/plugin-react](https://www.npmjs.com/package/@vitejs/plugin-react) | `5.0.4` | 5.0.4 | devDependencies |
| [typescript](https://www.npmjs.com/package/typescript) | `5.9.3` | 5.9.3 | devDependencies |
| [vite](https://www.npmjs.com/package/vite) | `7.1.9` | 7.1.9 | devDependencies |
| [@playwright/test](https://www.npmjs.com/package/@playwright/test) | `^1.56.0` | 1.64.0 | devDependencies |

## Frontend: все разрешённые пакеты

| Путь lockfile | Версия |
| --- | --- |
| `node_modules/@babel/code-frame` | 7.29.7 |
| `node_modules/@babel/compat-data` | 7.29.7 |
| `node_modules/@babel/core` | 7.29.7 |
| `node_modules/@babel/generator` | 7.29.8 |
| `node_modules/@babel/helper-compilation-targets` | 7.29.7 |
| `node_modules/@babel/helper-globals` | 7.29.7 |
| `node_modules/@babel/helper-module-imports` | 7.29.7 |
| `node_modules/@babel/helper-module-transforms` | 7.29.7 |
| `node_modules/@babel/helper-plugin-utils` | 7.29.7 |
| `node_modules/@babel/helper-string-parser` | 7.29.7 |
| `node_modules/@babel/helper-validator-identifier` | 7.29.7 |
| `node_modules/@babel/helper-validator-option` | 7.29.7 |
| `node_modules/@babel/helpers` | 7.29.10 |
| `node_modules/@babel/parser` | 7.29.9 |
| `node_modules/@babel/plugin-transform-react-jsx-self` | 7.29.7 |
| `node_modules/@babel/plugin-transform-react-jsx-source` | 7.29.7 |
| `node_modules/@babel/template` | 7.29.7 |
| `node_modules/@babel/traverse` | 7.29.10 |
| `node_modules/@babel/types` | 7.29.8 |
| `node_modules/@esbuild/aix-ppc64` | 0.25.12 |
| `node_modules/@esbuild/android-arm` | 0.25.12 |
| `node_modules/@esbuild/android-arm64` | 0.25.12 |
| `node_modules/@esbuild/android-x64` | 0.25.12 |
| `node_modules/@esbuild/darwin-arm64` | 0.25.12 |
| `node_modules/@esbuild/darwin-x64` | 0.25.12 |
| `node_modules/@esbuild/freebsd-arm64` | 0.25.12 |
| `node_modules/@esbuild/freebsd-x64` | 0.25.12 |
| `node_modules/@esbuild/linux-arm` | 0.25.12 |
| `node_modules/@esbuild/linux-arm64` | 0.25.12 |
| `node_modules/@esbuild/linux-ia32` | 0.25.12 |
| `node_modules/@esbuild/linux-loong64` | 0.25.12 |
| `node_modules/@esbuild/linux-mips64el` | 0.25.12 |
| `node_modules/@esbuild/linux-ppc64` | 0.25.12 |
| `node_modules/@esbuild/linux-riscv64` | 0.25.12 |
| `node_modules/@esbuild/linux-s390x` | 0.25.12 |
| `node_modules/@esbuild/linux-x64` | 0.25.12 |
| `node_modules/@esbuild/netbsd-arm64` | 0.25.12 |
| `node_modules/@esbuild/netbsd-x64` | 0.25.12 |
| `node_modules/@esbuild/openbsd-arm64` | 0.25.12 |
| `node_modules/@esbuild/openbsd-x64` | 0.25.12 |
| `node_modules/@esbuild/openharmony-arm64` | 0.25.12 |
| `node_modules/@esbuild/sunos-x64` | 0.25.12 |
| `node_modules/@esbuild/win32-arm64` | 0.25.12 |
| `node_modules/@esbuild/win32-ia32` | 0.25.12 |
| `node_modules/@esbuild/win32-x64` | 0.25.12 |
| `node_modules/@jridgewell/gen-mapping` | 0.3.13 |
| `node_modules/@jridgewell/remapping` | 2.3.5 |
| `node_modules/@jridgewell/resolve-uri` | 3.1.2 |
| `node_modules/@jridgewell/sourcemap-codec` | 1.6.0 |
| `node_modules/@jridgewell/trace-mapping` | 0.3.31 |
| `node_modules/@napi-rs/lzma-linux-x64-gnu` | 1.5.1 |
| `node_modules/@playwright/test` | 1.64.0 |
| `node_modules/@rolldown/pluginutils` | 1.0.0-beta.38 |
| `node_modules/@rollup/rollup-android-arm-eabi` | 4.64.6 |
| `node_modules/@rollup/rollup-android-arm64` | 4.64.6 |
| `node_modules/@rollup/rollup-darwin-arm64` | 4.64.6 |
| `node_modules/@rollup/rollup-darwin-x64` | 4.64.6 |
| `node_modules/@rollup/rollup-freebsd-arm64` | 4.64.6 |
| `node_modules/@rollup/rollup-freebsd-x64` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-arm-gnueabihf` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-arm-musleabihf` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-arm64-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-arm64-musl` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-loong64-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-loong64-musl` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-ppc64-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-ppc64-musl` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-riscv64-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-riscv64-musl` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-s390x-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-x64-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-linux-x64-musl` | 4.64.6 |
| `node_modules/@rollup/rollup-openbsd-x64` | 4.64.6 |
| `node_modules/@rollup/rollup-openharmony-arm64` | 4.64.6 |
| `node_modules/@rollup/rollup-win32-arm64-msvc` | 4.64.6 |
| `node_modules/@rollup/rollup-win32-ia32-msvc` | 4.64.6 |
| `node_modules/@rollup/rollup-win32-x64-gnu` | 4.64.6 |
| `node_modules/@rollup/rollup-win32-x64-msvc` | 4.64.6 |
| `node_modules/@types/babel__core` | 7.20.5 |
| `node_modules/@types/babel__generator` | 7.27.0 |
| `node_modules/@types/babel__template` | 7.4.4 |
| `node_modules/@types/babel__traverse` | 7.28.0 |
| `node_modules/@types/estree` | 1.0.9 |
| `node_modules/@types/react` | 19.3.0 |
| `node_modules/@types/react-dom` | 19.3.0 |
| `node_modules/@vitejs/plugin-react` | 5.0.4 |
| `node_modules/baseline-browser-mapping` | 2.11.28 |
| `node_modules/browserslist` | 4.29.3 |
| `node_modules/caniuse-lite` | 1.0.30001816 |
| `node_modules/convert-source-map` | 2.0.0 |
| `node_modules/csstype` | 3.2.3 |
| `node_modules/debug` | 4.4.3 |
| `node_modules/electron-to-chromium` | 1.5.454 |
| `node_modules/esbuild` | 0.25.12 |
| `node_modules/escalade` | 3.2.0 |
| `node_modules/fdir` | 6.5.0 |
| `node_modules/fsevents` | 2.3.3 |
| `node_modules/gensync` | 1.0.0-beta.2 |
| `node_modules/js-tokens` | 4.0.0 |
| `node_modules/jsesc` | 3.1.0 |
| `node_modules/json5` | 2.2.3 |
| `node_modules/lru-cache` | 5.1.1 |
| `node_modules/lucide-react` | 0.468.0 |
| `node_modules/ms` | 2.1.3 |
| `node_modules/nanoid` | 3.3.20 |
| `node_modules/node-releases` | 2.0.58 |
| `node_modules/picocolors` | 1.1.1 |
| `node_modules/picomatch` | 4.0.7 |
| `node_modules/playwright` | 1.64.0 |
| `node_modules/playwright-core` | 1.64.0 |
| `node_modules/postcss` | 8.5.30 |
| `node_modules/react` | 19.2.0 |
| `node_modules/react-dom` | 19.2.0 |
| `node_modules/react-refresh` | 0.17.0 |
| `node_modules/rollup` | 4.64.6 |
| `node_modules/scheduler` | 0.27.0 |
| `node_modules/semver` | 6.3.1 |
| `node_modules/source-map-js` | 1.2.2 |
| `node_modules/tinyglobby` | 0.2.17 |
| `node_modules/typescript` | 5.9.3 |
| `node_modules/update-browserslist-db` | 1.3.4 |
| `node_modules/vite` | 7.1.9 |
| `node_modules/yallist` | 3.1.1 |

## Системные компоненты

| Компонент | Режим / роль | Источник и установка | Проверка |
| --- | --- | --- | --- |
| Python 3.11–3.13 | Все исходные сборки | https://python.org/ ; выбирайте совместимый Python до uv sync | `python --version` |
| uv | Установка Python зависимостей | https://docs.astral.sh/uv/getting-started/installation/ | `uv --version` |
| FFmpeg + ffprobe | Все локальные медиа; libx264, AAC, libass/subtitles, xfade | https://ffmpeg.org/download.html ; пакет ОС либо portable bin через FELINEMA_FFMPEG/FELINEMA_FFPROBE | `python -m studio.doctor --mode export --smoke` |
| eSpeak NG 1.52.0 (проверен) | Бесплатный голос Story | https://github.com/espeak-ng/espeak-ng/releases ; Linux пакет espeak-ng; Windows runtime включён только в собранный полный пакет | `espeak-ng --version`, doctor --mode story |
| Chromium | Browser tests | пакет chromium; FELINEMA_CHROMIUM задаёт альтернативный бинарник | `npm run test:e2e` при работающих API/worker |
| Xvfb / Qt system libs | Linux GUI в облаке | scripts/setup_cloud.sh для Debian 13; обычной Linux машине нужна графическая сессия | `bash scripts/start_cloud.sh --smoke-test` |
| WebView2 Runtime | Windows GUI | https://developer.microsoft.com/microsoft-edge/webview2/ | Нативный smoke на Windows |
| DejaVu / Noto fonts | Кириллица и оформление | включённые assets/fonts с лицензиями | реальный render субтитров |
| llama.cpp | Необязательный local text/VLM | официальный https://github.com/ggml-org/llama.cpp ; pinned исторический runtime в examples/local_models/manifest.json | /v1/models затем настоящий inference |
| torch / diffusers / transformers | Только выбранный LTX runtime | [каталог](LOCAL_MODELS_RU.md), отдельная venv; не смешивать с ASR/runtime приложения | `local_animation.py --probe` затем inference |
| Adobe After Effects / aerender | Только AE | лицензированная установка Adobe; [инструкция](AFTER_EFFECTS_RU.md) | отдельный настоящий JSX + aerender smoke |
