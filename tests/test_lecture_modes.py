"""No-network checks that each menu choice only sends its own output."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from bot.capabilities import lecture as lec


class Modes(unittest.TestCase):
    def run_mode(self, mode):
        with tempfile.TemporaryDirectory() as work:
            src = Path(work) / "input"
            src.touch()
            b = Mock(mtproto=False)
            b.download_file.return_value = str(src)
            asr = Mock(return_value={"duration": 60, "segments": [{"start": 0, "text": "test"}], "neurons": 47})
            summaries = Mock(return_value={"text": "ملخص للتجربة", "neurons": 5})
            voice = Mock(return_value=("speech.ogg", 20))
            def convert(src, dst, seconds):
                Path(dst).touch()
                return seconds
            with patch.dict('os.environ', {'RUNNER_TEMP': work, 'ALLOWANCE_LOG': str(Path(work)/'ledger.json')}), \
                    patch.object(lec.Bot, 'from_env', return_value=b), patch.object(lec, '_info', return_value={'media': True, 'audio': True, 'duration': 60}), \
                    patch.object(lec, '_to_audio', side_effect=convert), patch.object(lec, '_estimate', return_value=10000), \
                    patch.object(lec, '_capacity', return_value=True) as capacity, patch.object(lec.transcribe, 'lecture', asr), \
                    patch.object(lec.transcribe, 'write_outputs', return_value={'pdf':'transcript.pdf'}), \
                    patch.object(lec.summarize, 'summarize', summaries), patch.object(lec.voice, 'speak', voice):
                self.assertEqual(lec.run({'mode': mode, 'chat_id':'1'}), 0)
            return b, capacity, asr, summaries, voice

    def test_audio(self):
        b, capacity, asr, summaries, voice = self.run_mode('audio')
        b.send_audio.assert_called_once()
        for fn in (b.send_text,b.send_document,capacity,asr,summaries,voice): fn.assert_not_called()

    def test_pdf(self):
        b, capacity, asr, summaries, voice = self.run_mode('pdf')
        b.send_document.assert_called_once(); asr.assert_called_once()
        for fn in (b.send_audio,summaries,voice): fn.assert_not_called()

    def test_summary(self):
        b, capacity, asr, summaries, voice = self.run_mode('summary')
        asr.assert_called_once(); summaries.assert_called_once()
        self.assertEqual(b.send_text.call_args.args[1], 'ملخص للتجربة')
        for fn in (b.send_document,b.send_audio,voice): fn.assert_not_called()

    def test_spoken(self):
        b, capacity, asr, summaries, voice = self.run_mode('spoken')
        asr.assert_called_once(); summaries.assert_called_once(); voice.assert_called_once()
        b.send_audio.assert_called_once(); b.send_document.assert_not_called()
        self.assertNotIn('ملخص للتجربة', [x.args[1] for x in b.send_text.call_args_list])

if __name__ == '__main__': unittest.main()
