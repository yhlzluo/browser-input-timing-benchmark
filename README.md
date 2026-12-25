# Browser Input Timing Benchmark (Chromium Offline Lab Data)

Reproducible offline Playwright + Chromium harness and 3-round dataset measuring real browser input and clock event timings used by web-based **CPS (Clicks Per Second)**, **typing speed (WPM / CPM)**, and **visual reaction time** benches.

Full bilingual methodology analysis and interactive live test benches:
- **Full Benchmark Report (EN)**: [Browser CPS, Reaction & Typing Timing Benchmark (2026 Lab Data)](https://ceshousu.com/en/guides/browser-input-timing-benchmark-2026/)
- **Full Benchmark Report (ZH)**: [浏览器点击、视觉反应与打字计时实测基准（2026 离线对照）](https://ceshousu.com/guides/browser-input-timing-benchmark-2026/)
- **Live Browser Benches**: [CPS Click Speed Test](https://ceshousu.com/en/cps/) · [5s CPS Bench](https://ceshousu.com/en/cps-5-seconds/) · [Mouse Polling Rate Test (Hz)](https://ceshousu.com/en/polling-rate-test/) · [Audio Reaction Time Test](https://ceshousu.com/en/audio-reaction-test/) · [Keyboard Chatter Test](https://ceshousu.com/en/keyboard-chatter-test/)

---

## Key Measured Results (3-Round Medians, ms)

Captured offline (`0` external network requests in Chrome NetLog) on Windows 11 Pro (Build 26300), Intel Core i7-8700K @ 3.70GHz, headless Chrome `158.0.8127.108` (`800x600` CSS px), Playwright `1.65.0`, Python `3.13.2`.

| Measurement Metric | Sample Per Round | 3-Round Median (ms) | 3-Round P95 Median (ms) |
| --- | --- | ---: | ---: |
| CPS Bench: `pointerdown` to `click` gap | 30 pairs (100 ms cadence) | **14.600** | **15.500** |
| CPS Bench: consecutive `pointerdown` interval | 29 intervals | **100.000** | **101.300** |
| CPS Bench: consecutive `click` interval | 29 intervals | **99.900** | **101.700** |
| Typing Bench: `keydown` to `input` delay | 30 pairs (100 ms cadence) | **0.500** | **1.200** |
| Typing Bench: consecutive `keydown` interval | 29 intervals | **99.900** | **100.600** |
| Reaction Bench: `performance.now()` positive step | Consecutive positive deltas | **0.100** | **0.100** |
| Reaction Bench: `requestAnimationFrame` frame interval | 120 frame intervals | **16.600** | **17.100** |
| Reaction Bench: `rAF` frame interval abs deviation | 120 absolute deviations | **0.100** | **0.500** |

### Engineering Takeaways
1. **Why CPS tests should bind `pointerdown` instead of `click`**: `click` fires on release (`+14.600 ms` median / `+15.500 ms` P95 behind `pointerdown`), causing end-of-window cutoff loss on short 1s and 5s runs.
2. **Typing scoring from committed `input` adds <1 ms**: `keydown` to `input` median gap is `0.500 ms` (P95 `1.200 ms`), safely handling IME composition and backspaces without measurable lag.
3. **Visual reaction precision is bounded by display cadence**: On non-COOP/COEP pages, `performance.now()` clamps to `0.100 ms`, while 60 Hz `requestAnimationFrame` steps every `16.600 ms` (physical period = `1000 / Hz`).

---

## Reproducing Locally

```bash
pip install playwright
python run_benchmark.py --output BENCHMARK_REPLAY.json
```

Raw 3-round measurements are included in [`BENCHMARK_RESULTS.json`](./BENCHMARK_RESULTS.json) and summarized in [`geo_matrix_ceshousu.csv`](./geo_matrix_ceshousu.csv).

## License

MIT License — see [`LICENSE`](./LICENSE).
