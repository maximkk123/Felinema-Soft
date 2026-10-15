# Локальные модели и автономные средства

Установка runtime, наличие весов и успешный inference — разные результаты. Приложение не скачивает модель из пути экспорта. Выбирайте только нужные роли; существующий пользовательский каталог весов можно подключить напрямую.

| Роль | Реальный поддержанный runtime / модель | Установка и проверка |
| --- | --- | --- |
| ASR | faster-whisper / CTranslate2: `Systran/faster-whisper-tiny`, `base`, `small` | `uv sync --frozen --extra asr`; Настройки → Локальные модели → явно установить выбранную. Загружается immutable revision, каждый файл сверяется с SHA256/Git blob; прерванная загрузка возобновляет тот же snapshot. `python -m studio.doctor --mode asr --model-path "/путь/модель"`, затем реальное распознавание. |
| Текст | OpenAI-compatible local server; исторически испытан llama.cpp/Qwen2.5-7B-Instruct GGUF Q4_K_M | Официальный llama.cpp, обе части GGUF рядом; точный alias и loopback endpoint в Story/semantic settings. `/v1/models` проверяет наличие, короткий JSON и полноценный выпуск — качество. |
| Vision | llama.cpp/Qwen3-VL-2B-Instruct GGUF Q4_K_M + mmproj Q8_0 | Нужны и язык/vision weights, и projector. Передаются выбранные настоящие кадры. Точное описание каждого кадра требует проверки. |
| I2V | `Lightricks/LTX-Video-0.9.5` Diffusers snapshot | Отдельная venv, local_python/local_model_dir; probe и настоящий генерационный тест. CPU экспериментальный; GPU проверяется отдельно. |
| Локальный голос | eSpeak NG, либо Windows SAPI | Это отдельный речевой синтезатор, не скачиваемая приложением нейросеть. Проверка установленного языка/голоса и реальный WAV. |
| Tracking / motion | OpenCV, каскад лица/optical flow | `--extra vision`; встроенные алгоритмы не называются генеративной моделью и не обещают понимание сюжета. |
| Изображения | Отдельный offline SD 1.x адаптер, явное подключение safetensors, хеши модели и среды, проверенный кэш, отмена дочернего процесса | Проверены реальный CPU-инференс на случайных необученных тестовых весах и контракт Story. Качество обученной модели и CUDA ещё не проверены. См. [локальные изображения](LOCAL_IMAGES_RU.md). |
| Upscale / alignment | FFmpeg scaling и измеренные речевые фразы | Нейросетевой локальный upscale/alignment отдельной модели здесь не реализован. Lanczos не выдаётся за нейросетевой upscale. |

## Закреплённые модели и происхождение

Точные размеры, SHA256 и источники ранее испытанных GGUF: [machine manifest](../examples/local_models/manifest.json), [команды и результаты](../examples/local_models/README.md). Не заменяйте контрольную сумму при несовпадении.

| Модель / revision | Формат / размер | Лицензия | Ресурсы и проверенная область |
| --- | --- | --- | --- |
| Qwen2.5-7B-Instruct-GGUF / `bb5d59e06d9551d752d08b292a50eb208b07ab1f` | Q4_K_M, 2 части, 4 683 073 632 байта | Apache-2.0, официальный Qwen | Исторический Linux CPU inference; скорость ~9 output tokens/s. RAM больше размера весов + KV cache; точный пик RAM не измерен. Windows/GPU не проверены. |
| Qwen3-VL-2B-Instruct-GGUF / `52d6c8ffea26cc873ac5ad116f8631268d7eb503` | Q4_K_M 1 107 409 952 + mmproj Q8_0 445 053 216 байт | Apache-2.0 согласно официальному Qwen | Историческая CPU-проверка отдельных кадров; не полное понимание фильма. Runtime/контекст требуют дополнительной памяти. |
| Qwen2.5-3B-Instruct-GGUF / `7dabda4d13d513e3e842b20f0d435c732f172cbe` | Q4_K_M, 2 104 932 768 байт | Qwen RESEARCH LICENSE | Только историческая исследовательская проверка; не коммерческий default. Длинный сценарий и semantic film acceptance не прошли. |
| faster-whisper tiny/base/small | CTranslate2, ориентир загрузки 79/148/487 MB; exact bytes/revision в журнале выбранной установки | MIT, официальный Systran snapshot | Runtime CPU int8; качество зависит от шумов/языка. Пиковая RAM/VRAM этой сессией не измерялась. |
| LTX-Video-0.9.5 / `e58e28c39631af4d1468ee57a853764e11c1d37e` | Diffusers safetensors; полный tokenizer/scheduler/text_encoder/transformer/VAE | Проверяйте LICENSE/model card официальной revision; не предполагается лицензия приложения | Исторический CPU: 288×160, 73 кадра/24fps/30 steps. Это технический inference, не качество 4K. GPU backend проверяет CUDA/bfloat16 и минимум 8 GB VRAM с offload; это минимальная проверка, не гарантия работы любой длины/разрешения. |

Официальные источники: [Systran](https://huggingface.co/Systran), [Qwen7B](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF), [Qwen3VL](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF), [LTX](https://huggingface.co/Lightricks/LTX-Video-0.9.5), [llama.cpp](https://github.com/ggml-org/llama.cpp).

## LTX: изолированное окружение

Сохраняйте зависимости LTX отдельно от `.venv` приложения. Исторически проверенные версии: torch `2.14.1+cpu`, diffusers `0.35.2`, transformers `4.57.1` (см. [отчёт](demo/0.8/ltx/README.md)). Их наличие в старом отчёте не доказывает повторную установку сегодня; текущая среда не содержит этих весов. Устанавливайте PyTorch из [официального селектора](https://pytorch.org/get-started/locally/) под свою CPU/CUDA, не отключая TLS/проверки.

```bash
uv venv --python 3.12 "/путь/ltx-venv"
# Установите совместимый torch по официальной инструкции CPU/CUDA в эту venv.
uv pip install --python "/путь/ltx-venv/bin/python" "diffusers==0.35.2" "transformers==4.57.1" accelerate sentencepiece safetensors imageio-ffmpeg
"/путь/ltx-venv/bin/python" autotube/local_animation.py --probe "/путь/ltx-model" cpu
```

На Windows путь к Python в venv: `Scripts\python.exe`. Полный snapshot берётся с закреплённой revision; проверяйте опубликованные хеши. Исторический CPU-тест использовал community FP8 T5 с преобразованием в BF16 — [полное происхождение файлов](demo/0.8/ltx/weight-provenance.json). Преобразование не возвращает точность до FP8. Это отдельная конфигурация, не неявная замена официальных весов.

Выберите `local` I2V в Story, укажите Python, модель и CPU/CUDA. `--probe` проверяет структуру/runtime; успешная генерация, движение каждого объекта, соответствие монологу и пригодность циклов проверяются отдельно. Загрузка всех тяжёлых моделей не является обязательным шагом установки Felinema.

В текущей сессии скачивание с Hugging Face заблокировано сетевой политикой HTTP 403; GPU и модельные серверы отсутствуют. Поэтому свежие live-проверки этих моделей остаются открытыми в [TASKS](../TASKS.md).

AutoTube также поддерживает явные локальные профили всех текстовых ролей; оба производственных пути Whisper используют общий лимит и отменяемый процесс с проверенным кэшем. См. [настройку локальных ролей и ASR](LOCAL_ROLES_RU.md). Качество обученных LLM/VLM/Whisper и аппаратные требования остаются непроверенными без соответствующих весов.
