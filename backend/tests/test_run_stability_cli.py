"""Private CLI no-clobber and safe-output policy checks."""
import json
from pathlib import Path

import pytest

from noticebridge import run_stability_cli as cli
from noticebridge.run_stability import KIND

ROOT = Path(__file__).resolve().parents[2] / 'devtools' / 'comparison-drift'


@pytest.fixture
def samples(tmp_path, monkeypatch):
    mapping = {}
    files = []
    for index, name in enumerate(('baseline', 'candidate', 'baseline'), 1):
        path = tmp_path / f'run-{index}.json'
        path.write_bytes((ROOT / f'{name}.json').read_bytes())
        mapping[path] = json.loads(path.read_text(encoding='utf-8'))
        files.append(path)

    def accepted(path, _label):
        if path not in mapping:
            raise cli.DriftCliError('Untrusted saved comparison source')
        return mapping[path]
    monkeypatch.setattr(cli, '_report_input', accepted)
    return tmp_path, files


def test_local_stability_writes_private_json_without_replace(samples):
    directory, files = samples
    path = directory / 'stability.json'
    result = cli.series_from_paths(files, path)
    assert result['kind'] == KIND
    assert result['run_count'] == 3
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['kind'] == KIND
    assert saved['run_count'] == 3
    assert not saved['official_authority_verified']
    assert not saved['release_approved']


def test_private_report_is_byte_stable_between_repeated_runs(samples):
    directory, files = samples
    first = directory / 'first.json'
    second = directory / 'second.json'
    cli.series_from_paths(files, first)
    cli.series_from_paths(files, second)
    assert first.read_bytes() == second.read_bytes()


def test_reject_existing_output_before_reading_any_pdf(samples, monkeypatch):
    directory, files = samples
    output = directory / 'stability.json'
    output.write_text('DO NOT REPLACE')
    def must_not_read(*_args):
        pytest.fail('Existing destination should be rejected before parsing')
    monkeypatch.setattr(cli, '_report_input', must_not_read)
    with pytest.raises(cli.StabilityCliError):
        cli.series_from_paths(files, output)
    assert output.read_text() == 'DO NOT REPLACE'


def test_refuses_symlink_output(samples):
    directory, files = samples
    private = directory / 'secret.json'
    private.write_text('confidential')
    target = directory / 'stability.json'
    target.symlink_to(private)
    with pytest.raises(cli.StabilityCliError):
        cli.series_from_paths(files, target)
    assert private.read_text() == 'confidential'


def test_requires_ordered_minimum_two_runs(samples):
    directory, files = samples
    for entries in ([], files[:1], files * 6):
        with pytest.raises(cli.StabilityCliError):
            cli.series_from_paths(entries, directory / 'output.json')


def test_invalid_later_report_cannot_publish_partial_file(samples, monkeypatch):
    directory, files = samples
    original = cli._report_input
    def fail_last(path, label):
        if path == files[-1]:
            raise cli.DriftCliError('Source contains rejected quote')
        return original(path, label)
    monkeypatch.setattr(cli, '_report_input', fail_last)
    output = directory / 'stability.json'
    with pytest.raises(cli.StabilityCliError, match='run 3'):
        cli.series_from_paths(files, output)
    assert not output.exists()


def test_rejected_cross_source_pair_writes_no_output(samples, monkeypatch):
    directory, files = samples
    original = cli._report_input
    def altered(path, label):
        data = original(path, label)
        if path == files[-1]:
            data = json.loads(json.dumps(data))
            data['documents'][0]['sha256'] = 'f' * 64
        return data
    monkeypatch.setattr(cli, '_report_input', altered)
    output = directory / 'stability.json'
    with pytest.raises(cli.StabilityCliError, match='Cannot reconcile'):
        cli.series_from_paths(files, output)
    assert not output.exists()


def test_cli_human_readable_message_omits_pdf_text(samples, capsys):
    directory, files = samples
    args = [option for path in files for option in ('--report', str(path))]
    result = cli.main([*args, '--output', str(directory / 'stability.json')])
    assert result == 0
    output = capsys.readouterr()
    assert 'Saved private stability assessment' in output.out
    assert 'Original' not in output.out
    assert 'Application deadline' not in output.out
    assert 'original.pdf' not in output.out
    assert output.err == ''


def test_cli_summary_json_omits_source_text(samples, capsys):
    directory, files = samples
    args = [option for path in files for option in ('--report', str(path))]
    assert cli.main([*args, '--output', str(directory / 'stability.json'),
                     '--summary-json']) == 0
    output = json.loads(capsys.readouterr().out)
    assert output['kind'] == KIND
    assert 'source_documents' not in output
    assert 'rows' not in output
    assert output['official_authority_verified'] is False


def test_cli_require_stable_reports_exit_code_two(samples, capsys):
    directory, files = samples
    args = [option for path in files for option in ('--report', str(path))]
    assert cli.main([*args, '--output', str(directory / 'stability.json'),
                     '--require-stable']) == 2
    assert 'release approved' not in capsys.readouterr().out.lower()


def test_private_selection_cannot_mark_unrelated_id(samples, monkeypatch):
    directory, files = samples
    monkeypatch.setattr(cli, '_review_input', lambda path: ['f999'])
    output = directory / 'stability.json'
    with pytest.raises(cli.StabilityCliError):
        cli.series_from_paths(files, output, baseline_review=directory / 'reviews.json')
    assert not output.exists()


def test_source_quote_does_not_appear_in_error_message(samples, monkeypatch, capsys):
    directory, files = samples
    def bad(*_args):
        raise cli.DriftCliError('Very private PDF source text')
    monkeypatch.setattr(cli, '_report_input', bad)
    args = [option for path in files for option in ('--report', str(path))]
    assert cli.main([*args, '--output', str(directory / 'stability.json')]) == 1
    output = capsys.readouterr()
    assert 'Very private' not in output.err
    assert 'Comparison run 1' in output.err


@pytest.mark.parametrize('suffix', ['.md', '.pdf', '.txt', '.csv', '.json.zip'])
def test_reject_non_json_output(samples, suffix):
    directory, files = samples
    with pytest.raises(cli.StabilityCliError):
        cli.series_from_paths(files, directory / f'result{suffix}')


def test_no_unexpected_console_diagnostics_without_reviewer_request(samples, capsys):
    directory, files = samples
    args = [option for path in files for option in ('--report', str(path))]
    assert cli.main([*args, '--output', str(directory / 'stability.json')]) == 0
    content = capsys.readouterr()
    assert content.err == ''
    assert not any(key in content.out.lower() for key in ('raw quote', 'reviewer name',
                                                      'coordinator key', 'pdf snippet'))
