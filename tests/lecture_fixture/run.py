"""Run the unmodified lecture pipeline without any Telegram credentials or sends."""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from bot.capabilities import lecture as lecture
from bot import allowance

FIXTURE = Path(__file__).with_name('lecture.mp3').resolve()
BASE = Path(os.environ.get('RUNNER_TEMP', tempfile.gettempdir()))
OUTPUT = BASE / 'synthetic-lecture-results'
OUTPUT.mkdir(exist_ok=True)


def write_json(name, value):
    (OUTPUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


class Recorder:
    mtproto = False

    def __init__(self):
        self.calls = []

    def download_file(self, *args, **kwargs):
        return str(FIXTURE)

    def record(self, method, **fields):
        self.calls.append({'method': method, **fields})
        write_json('simulated-deliveries.json', self.calls)

    def copy(self, path, name):
        dest = OUTPUT / name
        shutil.copyfile(path, dest)
        return {'file': name, 'bytes': dest.stat().st_size}

    def send_audio(self, chat_id, path, title, duration, reply_to=None):
        name = 'lecture-audio.ogg' if not self.calls else 'spoken-summary.ogg'
        self.record('sendAudio', title=title, seconds=duration, **self.copy(path, name))

    def send_document(self, chat_id, path, caption='', reply_to=None):
        name = Path(path).name
        if name == 'transcript.pdf':
            self.copy(Path(path).with_name('transcript.json'), 'whisper.json')
        self.record('sendDocument', caption=caption, **self.copy(path, name))

    def send_text(self, chat_id, text, reply_to=None):
        self.record('sendMessage', text=text)
        if 'خريطة للمذاكرة' in text:
            (OUTPUT / 'summary.txt').write_text(text + '\n', encoding='utf-8')


def main():
    if not all(os.environ.get(key) for key in ('CF_API_TOKEN', 'CF_ACCOUNT_ID')):
        write_json('run.json', {'error': 'Missing Workers AI configuration; no model call attempted.'})
        return 1
    recorder = Recorder()
    asr, summary = [], {}
    original_asr = lecture.transcribe._transcribe
    original_lecture = lecture.transcribe.lecture
    original_call = lecture.summarize._call
    original_summary = lecture.summarize.summarize

    def measured_asr(clip, *args, **kwargs):
        row = {'step': 'capacity ping' if Path(clip).name == 'ping.mp3' else 'Whisper'}
        asr.append(row)
        try:
            result = original_asr(clip, *args, **kwargs)
        except urllib.error.HTTPError as error:
            row['http_status'] = error.code
            raise
        row['neurons'] = (result.get('usage') or {}).get('neurons')
        return result

    def measured_lecture(*args, **kwargs):
        result = original_lecture(*args, **kwargs)
        write_json('whisper-raw.json', result)
        return result

    def measured_call(*args, **kwargs):
        try:
            return original_call(*args, **kwargs)
        except urllib.error.HTTPError as error:
            summary.setdefault('http_statuses', []).append(error.code)
            raise

    def measured_summary(*args, **kwargs):
        result = original_summary(*args, **kwargs)
        summary.update({key: result.get(key) for key in ('neurons', 'chunks', 'partial')})
        if result.get('text'):
            (OUTPUT / 'summary.txt').write_text(result['text'] + '\n', encoding='utf-8')
        return result

    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        ledger = Path(temp) / 'allowance.json'
        ledger = Path(os.environ.get('SYNTHETIC_LEDGER') or ledger)
        if not ledger.exists():
            shutil.copyfile(REPO / 'state/allowance.json', ledger)
        with patch.dict(os.environ, {'RUNNER_TEMP': temp, 'ALLOWANCE_LOG': str(ledger)}):
            prior_spend = allowance.spent(allowance.load())
            # No raw production logging reaches the public Actions logs. The
            # report contains only selected counts and synthetic content.
            stdout = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(io.StringIO()), \
                    patch.object(lecture.Bot, 'from_env', return_value=recorder), \
                    patch.object(lecture.transcribe, '_transcribe', measured_asr), \
                    patch.object(lecture.transcribe, 'lecture', measured_lecture), \
                    patch.object(lecture.summarize, '_call', measured_call), \
                    patch.object(lecture.summarize, 'summarize', measured_summary):
                code = lecture.run({'chat_id': '1', 'file_name': 'محاضرة تجريبية.mp3',
                                    'file_size': FIXTURE.stat().st_size})
            after_spend = allowance.spent(allowance.load())

        protocol_ok = 'transcript sent complete' in stdout.getvalue() and (OUTPUT / 'summary.txt').is_file() \
            and (OUTPUT / 'spoken-summary.ogg').is_file() and not summary.get('partial')
        stages = re.findall(r'(?m)^(?:voice attempt failed: \S+ \w+|spoken version failed: \w+|ERROR: [A-Za-z]+)', stdout.getvalue())
        write_json('run.json', {'pipeline_return_code': code, 'all_four_outputs': protocol_ok, 'asr': asr,
                              'summary': summary, 'safe_diagnostics': stages,
                              'prior_rolling_ledger_neurons': prior_spend,
                              'after_rolling_ledger_neurons': after_spend,
                              'estimated_neurons_left_including_probe': round(10000 - after_spend, 1),
                              'capacity_probe_cost_reported': all(row.get('neurons') is not None for row in asr if row['step'] == 'capacity ping')})
    print(f'Synthetic workflow: {len(recorder.calls)} simulated calls, four deliverables complete: {protocol_ok}')
    return 0 if code == 0 and protocol_ok else 1


if __name__ == '__main__':
    sys.exit(main())
