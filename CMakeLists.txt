cmake_minimum_required(VERSION 3.10)
project(perception-perf LANGUAGES CXX CUDA)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CUDA_ARCHITECTURES native)

if(MSVC)
  # MSVC has no -march=native: choose the instruction set explicitly.
  # Core Ultra (Arrow Lake): AVX2.  EVO-X2 (Zen 5): /arch:AVX512 is available.
  set(HOST_OPT    "/O2 /arch:AVX2")
  set(HOST_OPT_XC "/O2,/arch:AVX2")      # comma-separated form for -Xcompiler
else()
  set(HOST_OPT    "-O3 -march=native")
  set(HOST_OPT_XC "-O3,-march=native")
endif()

set(CMAKE_CXX_FLAGS_RELEASE  "${HOST_OPT} -DNDEBUG")
set(CMAKE_CUDA_FLAGS_RELEASE "-O3 -DNDEBUG -lineinfo -Xcompiler=${HOST_OPT_XC}")
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

find_package(rclcpp REQUIRED)
find_package(CUDAToolkit REQUIRED)
find_package(OpenCV REQUIRED)
find_package(benchmark REQUIRED)

add_executable(bench_backproject benchmarks/bench_backproject.cu)
target_link_libraries(bench_backproject PRIVATE benchmark::benchmark CUDA::cudart)
