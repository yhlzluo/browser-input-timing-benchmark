import argparse
from datetime import datetime
from fractions import Fraction
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile
import time

from playwright.sync_api import sync_playwright


ROUNDS = 3
PERIOD_MS = 100
HOLD_MS = 12
TEXT = 'abcdefghijklmnopqrstuvwxyzabcd'
FRAMES = 120
CLOCK_READS = 100_000
FLAGS = [
    '--proxy-server=http://127.0.0.1:1', '--proxy-bypass-list=<-loopback>',
    '--host-resolver-rules=MAP * ~NOTFOUND', '--disable-background-networking',
    '--disable-component-update', '--disable-sync', '--disable-quic', '--no-first-run',
    '--disable-search-engine-choice-screen', '--disable-domain-reliability',
    '--disable-client-side-phishing-detection', '--safebrowsing-disable-auto-update',
    '--component-updater=disable-pings',
    '--disable-features=SafeBrowsingHashPrefixRealTimeLookups,OptimizationHints,'
    'NetworkTimeServiceQuerying,AimEnabled,PreconnectToSearch,MediaRouter',
]
HTML = '''<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'">
<button id="target" type="button">Sample</button>
<input id="text" autocomplete="off" spellcheck="false">'''
SETUP = '''() => {
    window.samples = [];
    for (const [id, types] of [['target', ['pointerdown', 'pointerup', 'click']],
                                ['text', ['keydown', 'input']]]) {
        const node = document.getElementById(id);
        for (const type of types) node.addEventListener(type, event => {
            const listener_ms = performance.now();
            window.samples.push({type, listener_ms, event_ms: event.timeStamp,
                trusted: event.isTrusted, key: event.key ?? null, data: event.data ?? null});
        });
    }
    return {url: location.href, online: navigator.onLine, visibility: document.visibilityState,
        cross_origin_isolated: crossOriginIsolated};
}'''
CLOCKS = '''async ([reads, count]) => {
    const positive_steps_ms = [];
    let zero_steps = 0, negative_steps = 0, previous = performance.now();
    for (let index = 0; index < reads; index++) {
        const current = performance.now(), delta = current - previous;
        if (delta > 0) positive_steps_ms.push(delta);
        else if (delta === 0) zero_steps++;
        else negative_steps++;
        previous = current;
    }
    const raf_timestamps_ms = await new Promise((resolve, reject) => {
        const stamps = [], watchdog = setTimeout(() => reject(Error('rAF timeout')), 12000);
        function frame(stamp) {
            stamps.push(stamp);
            if (stamps.length === count + 1) { clearTimeout(watchdog); resolve(stamps); }
            else requestAnimationFrame(frame);
        }
        requestAnimationFrame(frame);
    });
    return {positive_steps_ms, zero_steps, negative_steps, raf_timestamps_ms};
}'''


def local_system():
    command = ('$cpu = @(Get-CimInstance Win32_Processor | ForEach-Object { $_.Name.Trim() });'
               '$os = Get-CimInstance Win32_OperatingSystem;'
               '@{cpu=$cpu; os=$os.Caption; os_version=$os.Version; os_build=$os.BuildNumber;'
               ' total_visible_memory_kib=$os.TotalVisibleMemorySize;'
               ' free_memory_before_chrome_kib=$os.FreePhysicalMemory} | ConvertTo-Json -Compress')
    result = subprocess.check_output(['powershell.exe', '-NoProfile', '-Command', command],
                                     timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
    return json.loads(result.decode('utf-8-sig'))


def chrome_path(override):
    candidates = [Path(override)] if override else [
        Path(os.environ[folder]) / 'Google/Chrome/Application/chrome.exe'
        for folder in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA') if folder in os.environ
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError('Google Chrome not found; pass --chrome with the executable path')


def summary(values):
    ordered = sorted(values)
    return {'n': len(ordered), 'median_ms': statistics.median(ordered),
            'p95_ms': ordered[math.ceil(0.95 * len(ordered)) - 1]}


def gaps(stamps):
    return [current - previous for previous, current in zip(stamps, stamps[1:])]


def wait_until(deadline):
    remaining = deadline - time.perf_counter()
    if remaining > 0:
        time.sleep(remaining)


def stamps(events, event_type):
    return [event['listener_ms'] for event in events if event['type'] == event_type]


def paired(events, event_types, first, last):
    observed = [event['type'] for event in events]
    if observed != list(event_types) * len(TEXT) or not all(event['trusted'] for event in events):
        raise RuntimeError(f'Unexpected event order/count/trust: {observed}')
    elapsed = [end - start for start, end in zip(stamps(events, first), stamps(events, last))]
    if min(elapsed) < 0:
        raise RuntimeError('Nonmonotonic paired event samples')
    return elapsed


def click_round(page, coordinates):
    page.mouse.move(*coordinates)
    page.evaluate('window.samples = []')
    start = time.perf_counter() + 0.025
    for index in range(len(TEXT)):
        wait_until(start + index * PERIOD_MS / 1000)
        page.mouse.down()
        time.sleep(HOLD_MS / 1000)
        page.mouse.up()
    events = page.evaluate('window.samples')
    differences = paired(events, ('pointerdown', 'pointerup', 'click'), 'pointerdown', 'click')
    return {'events': events, 'pointerdown_to_click': summary(differences),
            'pointerdown_interval': summary(gaps(stamps(events, 'pointerdown'))),
            'click_interval': summary(gaps(stamps(events, 'click')))}


def typing_round(page):
    page.evaluate('''() => {
        const field = document.getElementById('text');
        field.value = ''; field.focus(); window.samples = [];
    }''')
    start = time.perf_counter() + 0.025
    for index, character in enumerate(TEXT):
        wait_until(start + index * PERIOD_MS / 1000)
        page.keyboard.press(character)
    wait_until(start + len(TEXT) * PERIOD_MS / 1000)
    events, value = page.evaluate("[window.samples, document.getElementById('text').value]")
    differences = paired(events, ('keydown', 'input'), 'keydown', 'input')
    if value != TEXT or ''.join(event['data'] for event in events if event['type'] == 'input') != TEXT:
        raise RuntimeError(f'Unexpected text: {value!r}')
    minutes = Fraction(len(TEXT) * PERIOD_MS, 60_000)
    cpm = len(value) / minutes
    wpm = Fraction(len(value), 5) / minutes
    if (cpm, wpm) != (600, 120):
        raise RuntimeError('Unexpected exact nominal typing conversion')
    return {'events': events, 'text': value, 'characters': len(value),
            'nominal_window_ms': len(TEXT) * PERIOD_MS, 'nominal_cpm': int(cpm), 'nominal_wpm': int(wpm),
            'keydown_to_input': summary(differences),
            'keydown_interval': summary(gaps(stamps(events, 'keydown')))}


def clock_round(page):
    result = page.evaluate(CLOCKS, [CLOCK_READS, FRAMES])
    steps = result['positive_steps_ms']
    intervals = gaps(result['raf_timestamps_ms'])
    if (not steps or result['negative_steps'] or min(intervals) <= 0 or len(intervals) != FRAMES
            or len(steps) + result['zero_steps'] != CLOCK_READS):
        raise RuntimeError('Unexpected clock observation counts or ordering')
    center = statistics.median(intervals)
    result.update({'positive_step': {**summary(steps), 'min_ms': min(steps)},
                   'raf_interval': summary(intervals),
                   'raf_absolute_deviation': summary([abs(interval - center) for interval in intervals])})
    return result


def aggregate(rounds, metrics):
    return {metric: {statistic: statistics.median(item[metric][statistic] for item in rounds)
                     for statistic in rounds[0][metric] if statistic != 'n'} for metric in metrics}


def network_audit(netlog, page_requests):
    log = json.loads(netlog.read_text(encoding='utf-8'))
    event_types = log['constants']['logEventTypes']
    source_types = log['constants']['logSourceType']
    request_types = {event_types[name] for name in ('URL_REQUEST_START_JOB', 'REQUEST_ALIVE')
                     if name in event_types}
    if 'URL_REQUEST_START_JOB' not in event_types or 'URL_REQUEST' not in source_types:
        raise RuntimeError('Chrome NetLog lacks URL request event definitions')
    network_jobs = {event['source']['id']: event['params']['url'].split('?')[0] for event in log['events']
                    if event['source']['type'] == source_types['URL_REQUEST']
                    and event['type'] in request_types
                    and str(event.get('params', {}).get('url', '')).lower().startswith(
                        ('http://', 'https://', 'ws://', 'wss://'))}
    if page_requests or network_jobs:
        raise RuntimeError(f'Offline audit did not pass: {page_requests!r}, {network_jobs!r}')
    return {'browser_http_https_ws_wss_request_sources': len(network_jobs),
            'context_page_requests': len(page_requests), 'proxy': 'http://127.0.0.1:1',
            'audit': 'Chrome NetLog URL_REQUEST sources and Playwright context request events'}


def run(chrome):
    started = datetime.now().astimezone().isoformat(timespec='seconds')
    system = local_system()
    page_requests = []
    temp_root = Path(tempfile.gettempdir()).resolve()
    temp = tempfile.TemporaryDirectory(dir=temp_root, prefix='ceshousu-offline-')
    folder = Path(temp.name).resolve()
    if folder.parent != temp_root or not folder.name.startswith('ceshousu-offline-'):
        raise RuntimeError(f'Unexpected temporary path: {folder}')
    try:
        netlog = folder / 'netlog.json'
        profile = folder / 'profile'
        profile.mkdir()
        (profile / 'Local State').write_text(json.dumps({
            'component_updates': {'component_updates_enabled': False},
        }), encoding='utf-8')
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile), executable_path=str(chrome), headless=True,
                offline=True, service_workers='block', viewport={'width': 800, 'height': 600},
                args=[*FLAGS, f'--log-net-log={netlog}'], timeout=15_000)
            try:
                if len(context.pages) != 1:
                    raise RuntimeError('Expected a single browser tab')
                context.on('request', lambda request: page_requests.append(request.url))
                page = context.pages[0]
                chrome_version = context.new_cdp_session(page).send('Browser.getVersion')['product']
                page.set_content(HTML, timeout=8000)
                state = page.evaluate(SETUP)
                if state['url'] != 'about:blank' or state['online'] or state['visibility'] != 'visible':
                    raise RuntimeError(f'Unexpected page state: {state}')
                box = page.locator('#target').bounding_box(timeout=5000)
                coordinates = (box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                click = [click_round(page, coordinates) for _ in range(ROUNDS)]
                typing = [typing_round(page) for _ in range(ROUNDS)]
                clock = [clock_round(page) for _ in range(ROUNDS)]
            finally:
                context.close()
        audit = network_audit(netlog, page_requests)
    finally:
        temp.cleanup()
    if folder.exists():
        raise RuntimeError(f'Temporary directory remains: {folder}')
    return {
        'started_at': started, 'finished_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'environment': {**system, 'chrome': chrome_version, 'chrome_path': str(chrome),
                        'python': platform.python_version(), 'playwright': version('playwright'),
                        'page': state, 'viewport_css_px': [800, 600], 'headless': True},
        'protocol': {'rounds_per_group': ROUNDS, 'pairs_per_round': len(TEXT),
                     'target_period_ms': PERIOD_MS, 'mouse_hold_sleep_ms': HOLD_MS,
                     'raf_intervals_per_round': FRAMES, 'clock_deltas_per_round': CLOCK_READS,
                     'primary_clock': 'performance.now() read at listener entry',
                     'p95': 'nearest rank, ceil(0.95*n); aggregate is median of per-round estimates'},
        'offline_audit': {**audit, 'temporary_directory_removed': True, 'tabs': 1},
        'A_click': {'rounds': click, 'median_of_rounds': aggregate(click, (
            'pointerdown_to_click', 'pointerdown_interval', 'click_interval'))},
        'B_typing': {'rounds': typing, 'median_of_rounds': aggregate(typing, (
            'keydown_to_input', 'keydown_interval')), 'nominal_cpm': 600, 'nominal_wpm': 120},
        'C_clock': {'rounds': clock, 'median_of_rounds': aggregate(clock, (
            'positive_step', 'raf_interval', 'raf_absolute_deviation')),
            'physical_frame_interval_ms_1000_div_hz': {str(hz): 1000 / hz for hz in (60, 120, 144)}},
    }


def main():
    parser = argparse.ArgumentParser(description='Offline Windows Chrome event timing benchmark')
    parser.add_argument('--chrome', help='Path to installed Google Chrome executable')
    parser.add_argument('--output', type=Path, default=Path(__file__).with_name('BENCHMARK_RESULTS.json'))
    args = parser.parse_args()
    result = run(chrome_path(args.chrome))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                           encoding='utf-8')
    print(args.output.resolve())


if __name__ == '__main__':
    main()
