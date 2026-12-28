// benchmarks/bench_backproject.cpp
#include <benchmark/benchmark.h>
#include <vector>

static void BM_BackprojectCPU(benchmark::State& state) {
  const int w = state.range(0), h = state.range(0) * 3 / 4;
  std::vector<float> depth(w * h, 1.5f), xyz(3 * w * h);
  const float fx = 500, fy = 500, cx = w / 2.f, cy = h / 2.f;

  for (auto _ : state) {
    for (int v = 0; v < h; ++v)
      for (int u = 0; u < w; ++u) {
        const float z = depth[v * w + u];
        float* p = &xyz[3 * (v * w + u)];
        p[0] = (u - cx) * z / fx; p[1] = (v - cy) * z / fy; p[2] = z;
      }
    benchmark::DoNotOptimize(xyz.data());
  }
  state.SetItemsProcessed(state.iterations() * w * h);
}
BENCHMARK(BM_BackprojectCPU)->Arg(640)->Arg(1280)->Arg(1920);
BENCHMARK_MAIN();