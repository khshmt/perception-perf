cmake_minimum_required(VERSION 3.10)
project(perception-perf LANGUAGES CXX CUDA)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CUDA_ARCHITECTURES native)
set(CMAKE_CXX_FLAGS_RELEASE "-O3 -march=native")
set(CMAKE_CUDA_FLAGS_RELEASE "-O3 -lineinfo -Xcompiler=-O3,-march=native")

find_package(rclcpp REQUIRED)
find_package(CUDAToolkit REQUIRED)
find_package(OpenCV REQUIRED)
find_package(benchmark REQUIRED)

add_executable(bench_backproject benchmarks/bench_backproject.cu)
target_link_libraries(bench_backproject PRIVATE benchmark::benchmark CUDA::cudart)
