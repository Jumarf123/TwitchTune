import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from codex_client import Codex, CodexError, failure, install
from lyrics_transcript import audition, clip, disagreement, improve, parse, preview, recognize, targets, transcribe


def part(start=0, voice='1', text='Тест', unclear=False):
    return dict(start=start, voice=voice, text=text, section='Куплет 1', unclear=unclear)


def response(*parts, review=-1):
    return json.dumps(dict(parts=list(parts), review=review), ensure_ascii=False)


class TranscriptTests(unittest.TestCase):
    def test_intervals_repeats_and_languages(self):
        parts = parse(response(part(2, text='Снег[[след]]'), part(5, '2', 'Snow'),
                               part(7, '1', '=2'), part(11, '0', '')), 12)
        self.assertEqual([(p['start'], p['end']) for p in parts], [(0,2),(2,5),(5,7),(7,11),(11,12)])
        self.assertEqual(parts[3]['text'], 'Снег[[след]]')
        self.assertEqual(parts[2]['text'], 'Snow')
        self.assertEqual(targets(parts, None), [2, 7])

    def test_invalid_times_invalid_voice_and_forward_reference(self):
        for bad in (part(-1), part(5), part(10), part(7, 'Bob'), part(6, text='=9')):
            with self.assertRaises(ValueError):
                parse(response(part(5), bad), 10)

    def test_preview_only_closed_intervals(self):
        draft = response(part(), part(4, '2'), part(9))
        available = preview(draft[:draft.rindex('{"start"')+3], 12)
        self.assertEqual(len(available), 1)
        self.assertEqual(available[0]['end'], 4)
        self.assertEqual(preview(draft, 12), parse(draft, 12))

    def test_four_pass_limit_and_early_finish(self):
        bad = response(part(text='Строка [неразборчиво]', unclear=True))
        clean = response(part(text='Строка текста', unclear=False), review=0)
        for results in ([clean], [bad,clean], [bad,bad,clean], [bad]*4):
            client = Mock()
            client.listen.side_effect = results
            with patch('lyrics_transcript.clip'):
                parts, passes, note = recognize(client, 'audio', 12, 9, Path('.'), Mock(), lambda:False, '', '', [])
            self.assertEqual(passes, len(results))
            self.assertEqual((parts[0]['start'], parts[0]['end']), (12,21))
            self.assertEqual(parts[0]['unclear'], len(results) == 4)
            self.assertFalse(note)

    def test_placeholder_is_not_a_valid_result_or_a_timeline(self):
        failed = response(part(0, '?', '[неразборчиво]', True))
        recovered = response(part(0, '0', ''), part(7, '1', 'Строка'), part(14, '2', 'Ответ'))
        client, progress = Mock(), Mock()
        client.listen.side_effect = [failed, recovered]
        with patch('lyrics_transcript.clip') as prepare:
            parts, passes, _ = recognize(client, 'song', 0, 116, Path('.'), progress, lambda:False, '', '', [])
        self.assertEqual(passes, 2)
        self.assertEqual([call.args[3] for call in prepare.call_args_list], [.76, 1])
        self.assertEqual([p['start'] for p in parts], [0,7,14])
        self.assertEqual([p['voice'] for p in parts], ['0','1','2'])
        self.assertNotIn('[неразборчиво]', str(progress.call_args_list))
        client.listen.side_effect = [failed, failed]
        with patch('lyrics_transcript.clip'), self.assertRaises(CodexError) as err:
            recognize(client, 'song', 0, 85, Path('.'), progress, lambda:False, '', '', [])
        self.assertEqual(err.exception.action, 'empty')

    def test_instrumental_and_live_first_line(self):
        progress, client = Mock(), Mock()
        def listen(audio, prompt, schema, partial):
            raw = response(part(text='Строка на экране'), review=0)
            partial(raw[:raw.index('экране')])
            return raw
        client.listen.side_effect = listen
        with patch('lyrics_transcript.clip'):
            _, passes, _ = recognize(client, 'song', 0, 15, Path('.'), progress, lambda:False, '', '', [])
            self.assertTrue(progress.call_args.args[1][0]['draft'])
            self.assertEqual(passes, 1)
            client.listen.side_effect = [response(part(0, '0', ''))]
            parts, passes, _ = recognize(client, 'song', 0, 15, Path('.'), progress, lambda:False, '', '', [])
            self.assertEqual(passes, 1)
            self.assertEqual(parts[0]['voice'], '0')

    def test_stereo_replay_uses_original_samples(self):
        import wave
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            frames = bytes(range(256))*750
            with wave.open(str(path / 'input.wav'), 'wb') as audio:
                audio.setparams((2, 2, 48000, 0, 'NONE', 'NONE'))
                audio.writeframes(frames)
            for speed in [1, .76]:
                name = path / f'{speed}.wav'
                clip(path / 'input.wav', 0, 1, speed, name, lambda:False)
                with wave.open(str(name), 'rb') as audio:
                    self.assertEqual(audio.getnchannels(), 2)
                    self.assertEqual(audio.getframerate(), round(48000*speed))
                    self.assertEqual(audio.readframes(48000), frames)

    def test_blind_second_listen_keeps_clear_parts_and_checks_conflicts(self):
        client = Mock()
        heard = 'Раз два три четыре'
        original = response(part(0), part(5, '2', 'Другая строка не та', True), part(12))
        focused = response(part(4, '2', heard))
        client.listen.side_effect = [original, focused, focused]
        with patch('lyrics_transcript.clip') as prepare:
            parts, passes, note = recognize(client, 'audio', 12, 14, Path('.'), Mock(), lambda:False, '', '', [])
        self.assertEqual(passes, 3)
        self.assertGreaterEqual(len(prepare.call_args_list), 2)
        self.assertEqual([p['text'] for p in parts], ['Тест', heard, 'Тест'])
        self.assertEqual(parts[1]['start'], 16)
        self.assertEqual(parts[1]['voice'], '2')
        self.assertFalse(note)
        self.assertFalse(disagreement('У окна зажёгся свет', 'у окна зажегся свет!'))

    def test_second_pass_folds_split_reply_into_unclear_interval(self):
        client = Mock()
        client.listen.return_value = json.dumps({'parts': [
            {'start': 0, 'text': 'Первая строка', 'unclear': False},
            {'start': 8, 'text': 'Вторая строка', 'unclear': False},
        ]}, ensure_ascii=False)
        parts = [dict(part(0, text='[неразборчиво]', unclear=True), end=20)]
        with patch('lyrics_transcript.clip'):
            result = audition(client, 'audio', 0, 20, Path('.'), parts, {0}, {0: []}, 1, lambda:False)
        self.assertEqual(result[0]['text'], 'Первая строка\nВторая строка')
        self.assertFalse(result[0]['unclear'])

    def test_limit_stops_retries_without_losing_best(self):
        client = Mock()
        client.listen.side_effect = [response(part(unclear=True)), failure('usageLimitExceeded')]
        with patch('lyrics_transcript.clip'):
            parts, passes, note = recognize(client, 'audio', 0, 9, Path('.'), Mock(), lambda:False, '', '', [])
        self.assertEqual(passes, 2)
        self.assertIn('Лимит', note)
        self.assertEqual(parts[0]['text'], 'Тест')
        client.close.assert_called_once()

    def test_local_repair_preserves_unselected_parts_and_undo(self):
        original = parse(response(part(), part(8, '2', 'Day[[they]]'), part(14, '1')), 22)
        saved = dict(parts=original, duration=22, passes=1)
        client = Mock()
        client.listen.return_value = response(part(0, '2', 'Day'), part(4,'1','Clouds'))
        with patch('lyrics_transcript.clip') as clip:
            revised = improve(client, 'song', saved, None, Mock(), lambda:False)
        self.assertEqual(clip.call_args.args[1:3], (8,6))
        self.assertEqual(revised['previous'], saved)
        self.assertEqual(revised['parts'][0], original[0])
        self.assertEqual(revised['parts'][-1], original[-1])
        self.assertEqual(revised['parts'][2]['start'], 12)
        self.assertEqual(revised['parts'][2]['end'], 14)
        self.assertEqual(original[1]['text'], 'Day[[they]]')
        self.assertEqual(targets(original, 0), [0])
        with self.assertRaises(CodexError):
            targets(original, 13)

    def test_weakest_part_and_worse_correction(self):
        original = parse(response(part(),part(7,'2'),review=7), 12)
        self.assertEqual(targets(original, None), [7])
        client = Mock()
        client.listen.return_value = response(part(0, '0', ''))
        with patch('lyrics_transcript.clip'):
            result = improve(client, 'song', dict(parts=original), None, Mock(), lambda:False)
        self.assertEqual(original, result['parts'])
        self.assertNotIn('previous', result)

    def test_cancel_stops_client(self):
        client = Mock()
        with self.assertRaises(CodexError) as err:
            transcribe(client, 'song', Mock(), lambda:True)
        self.assertEqual(err.exception.action, 'cancelled')
        client.close.assert_called_once()

    def test_auth_version_and_quota_errors(self):
        for reason, action in [('401','login'), ('unknown variant localAudio','update'),
                               ('rateLimitExceeded','limit'), ('usageLimitExceeded','limit'),
                               ('insufficient credits','limit'), ('429','limit'), ('serverOverloaded','retry')]:
            issue = failure(dict(codexErrorInfo=reason, message='private-data'))
            self.assertEqual(issue.action, action)
            self.assertNotIn('private-data', str(issue))
        reset = int(time.time())+600
        issue = failure('usageLimitExceeded', dict(primary={'usedPercent':100, 'resetsAt':reset}))
        self.assertIn(time.strftime('%H:%M', time.localtime(reset)), str(issue))

    def test_cli_marker_skips_account_and_model_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = Codex(temp)
            cli.folder.mkdir()
            exe = cli.folder / 'codex.exe'
            exe.write_bytes(b'fake')
            cli.marker.write_text(json.dumps([str(exe.resolve()),4,exe.stat().st_mtime_ns]))
            cli.call = Mock()
            with patch('codex_client.subprocess.Popen') as popen, patch('codex_client.threading.Thread'):
                popen.return_value.poll.return_value = None
                cli.connect(lambda:False, Mock(), 'start')
                cli.connect(lambda:False, Mock(), 'start')
                self.assertEqual(cli.call.call_count, 1)
                self.assertEqual(cli.call.call_args.args, ('initialize',))
                cli.close()

    def test_installer_verifies_archive_before_replacing_private_cli(self):
        name = 'codex-x86_64-pc-windows-msvc.exe'
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w:gz') as package:
            info = tarfile.TarInfo(name)
            info.size = 3
            package.addfile(info, io.BytesIO(b'new'))
        data = archive.getvalue()
        asset = dict(name=name+'.tar.gz', size=len(data), digest='invalid',
                     browser_download_url='https://github.com/openai/codex/releases/download/test/fixture')
        with tempfile.TemporaryDirectory() as temp, patch('requests.get') as request:
            folder = Path(temp)
            exe = folder / 'codex.exe'
            exe.write_bytes(b'old')
            reply = request.return_value.__enter__.return_value
            reply.json.return_value = {'assets':[asset]}
            reply.iter_content.return_value = [data]
            with self.assertRaises(ValueError):
                install(folder, Mock(), lambda:False)
            self.assertEqual(exe.read_bytes(), b'old')
            asset['digest'] = 'sha256:'+hashlib.sha256(data).hexdigest()
            install(folder, Mock(), lambda:False)
            self.assertEqual(exe.read_bytes(), b'new')
