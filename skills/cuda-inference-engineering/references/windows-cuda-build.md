# Сборка C++/CUDA-движков на Windows (VS 2022 + Ninja + CUDA 12.8)

## Защита от неверного `nvcc`

Если в системе установлено несколько CUDA Toolkit (например 12.8 и 13.2), генератор Visual Studio может молча подхватить более новый `nvcc` из `CUDA_PATH`.

- Используй **Ninja** из Developer PowerShell / после `vcvars64.bat`.
- Задавай компилятор явно:
  - `$env:CUDAToolkit_ROOT = "C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.8"`
  - `-DCMAKE_CUDA_COMPILER="C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.8/bin/nvcc.exe"`
- Всегда проверяй в логе `cmake` фактическую версию `CUDA compiler identification` до запуска сборки.

## Защита системного диска `C:\`

Компиляция CUDA + шаблонных C++-ядер создаёт гигабайты `.obj` и временных файлов `cl.exe`/`nvcc`.

- Если на `C:\` мало места, выноси `TEMP`, `TMP` и каталог сборки на отдельный быстрый диск:
  ```powershell
  $env:TEMP = "<BUILD_ROOT>\tmp"
  $env:TMP  = "<BUILD_ROOT>\tmp"
  ```
- Не перегружай RAM при линковке/компиляции CUDA: на 6-ядерном CPU оптимально `-j 4` .. `-j 6`.

## Типовая конфигурация под Ada (`sm_89`) для Tundra / Strata

```powershell
cmake -S engine -B <BUILD_DIR> -G Ninja `
  -DCMAKE_BUILD_TYPE=Release `
  -DSTRATA_ENABLE_CUDA=ON -DSTRATA_NATIVE_EXPERTS=ON `
  -DSTRATA_GEOMETRY=q4_lite -DCMAKE_CUDA_ARCHITECTURES="89-real" `
  -DSTRATA_WINDOW_MAX_T=16 -DSTRATA_PORTABLE=OFF -DSTRATA_Q6K_EXPERTS=ON
cmake --build <BUILD_DIR> --target strata -j 6
```

## Упаковка рантайма

Рядом с собранным бинарником складывай ровно те CUDA DLL, с которыми он собран (`cudart64_12.dll`, `cublas64_12.dll`, `cublasLt64_12.dll`, `VCOMP140.DLL`), и фиксируй SHA-256 исполняемого файла. Предыдущий рабочий билд не перезаписывай — держи отдельные каталоги по версиям.

## Типовые проблемы портирования на Windows/MSVC

- POSIX-вызовы (`open`/`O_RDONLY`/`pread`) оборачивай в `#ifndef _WIN32`.
- Проверяй захардкоженные `CUDA_ARCHITECTURES` в подпроектах (`src/CMakeLists.txt` иногда зашивает `86` вместо `${CMAKE_CUDA_ARCHITECTURES}`).
- Для CCCL/CUB в `llama.cpp`-форках (например Betelgeuse) проверяй совместимость версии `GGML_CUDA_CCCL_VERSION` с CUDA 12.8.
