"""Bug bash 2, slice A01: changelog and factory skills.

Each test names the finding it proves (A01-nn). Run: python3 -m unittest tests.test_bb2_a01
"""
import contextlib
import importlib.util
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / 'generated-skills'
CLAUDE = ROOT / '.claude' / 'skills'
PY = sys.executable
C_LOCALE = {'LC_ALL': 'C', 'LANG': 'C', 'PYTHONCOERCECLOCALE': '0', 'PYTHONUTF8': '0'}


def load(skill, rel, base=GEN):
    """Import <base>/<skill>/<rel> with its sibling modules importable by name."""
    folder = (base / skill / rel).parent
    entry = str(folder)
    if entry in sys.path:
        sys.path.remove(entry)
    sys.path.insert(0, entry)
    for p in folder.glob('*.py'):          # forget same-named modules of another skill
        sys.modules.pop(p.stem, None)
    name = Path(rel).stem
    spec = importlib.util.spec_from_file_location(name, folder / Path(rel).name)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_py(code, cwd, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run([PY, '-c', code], cwd=str(cwd), env=env, capture_output=True,
                          text=True, encoding='utf-8', stdin=subprocess.DEVNULL)


def git(cwd, *args):
    return subprocess.run(['git', '-c', 'user.name=T', '-c', 'user.email=t@e.x', *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding='utf-8', check=True).stdout


def make_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, 'init', '-q')
    return path


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.addCleanup(self._td.cleanup)


# --------------------------------------------------------------------------- agent-factory
class TestAgentFactory(unittest.TestCase):
    def setUp(self):
        self.gen = load('agent-factory', 'agent_generator.py').AgentGenerator()

    def test_a01_01_none_values_not_written_as_text(self):
        out = self.gen.generate_agent({
            'agent_name': 'my-agent', 'description': 'd', 'system_prompt': None,
            'field': None, 'expertise': None})
        self.assertFalse(out.rstrip().endswith('None'))
        self.assertNotIn('field: None', out)
        self.assertNotIn('expertise: None', out)

    def test_a01_02_multiline_description_stays_in_frontmatter(self):
        out = self.gen.generate_agent({
            'agent_name': 'my-agent', 'description': 'Line one\nLine two', 'system_prompt': 'body'})
        self.assertIn('description: Line one Line two\n', out)
        self.assertTrue(self.gen.validate_yaml_format(out.split('\nbody')[0])['valid'])


# --------------------------------------------------------------------------- slash-command-factory
class TestSlashCommand(unittest.TestCase):
    def setUp(self):
        self.val = load('slash-command-factory', 'validator.py').CommandValidator()
        self.gen = load('slash-command-factory', 'command_generator.py').SlashCommandGenerator()

    def test_a01_02_multiline_description_slash(self):
        text = self.gen._create_command_file('First\nSecond', None, None, None, 'body')
        self.assertIn('description: First Second\n', text)

    def test_a01_03_needs_arguments_whole_words(self):
        self.assertFalse(self.gen._needs_arguments('Perform backup'))      # "for" inside "perform"
        self.assertFalse(self.gen._needs_arguments('Information desk'))
        self.assertTrue(self.gen._needs_arguments('Create a report'))
        self.assertTrue(self.gen._needs_arguments('Tools for writers'))

    def test_a01_04_agent_step_numbering(self):
        body = self.gen._create_command_body_from_answers({
            'purpose': 'Do x', 'output_type': 'action', 'launches_agents': True, 'agent_names': ['a']})
        self.assertIn('1. **Execute Action**', body)
        self.assertIn('2. **Launch Agents**', body)
        self.assertNotIn('3. **Launch Agents**', body)

    def test_a01_05_none_and_list_tools(self):
        self.assertEqual(self.gen._determine_folders({'purpose': 'x', 'tools': None}), [])
        self.assertEqual(self.gen._determine_folders({'purpose': 'x', 'tools': ['Bash(ls:*)']}), ['scripts'])
        text = self.gen._create_command_file('d', None, ['Read', 'Grep'], None, 'b')
        self.assertIn('allowed-tools: Read, Grep\n', text)

    def test_a01_06_git_bash_permission_not_warned(self):
        res = self.val.validate_bash_permissions('Bash(git status:*), Bash(git diff:*)')
        self.assertEqual(res['warnings'], [])
        res = self.val.validate_bash_permissions('Bash(curl:*)')
        self.assertEqual(len(res['warnings']), 1)

    def test_a01_07_prices_are_not_positional_args(self):
        content = '---\ndescription: d\n---\n\nPlans cost $15 or $5.99 or $1,000.\n'
        self.assertEqual(self.val.validate_arguments_usage(content)['errors'], [])
        self.assertTrue(self.val._check_arguments(content)[0])
        self.assertTrue(self.val.validate_arguments_usage('use $1 and $2')['errors'])

    def test_a01_08_presets_read_as_utf8(self):
        r = run_py('import command_generator as c; c.SlashCommandGenerator()',
                   GEN / 'slash-command-factory', C_LOCALE)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])


# --------------------------------------------------------------------------- hook-factory
class TestHookInstaller(TmpCase):
    def setUp(self):
        super().setUp()
        self.inst = load('hook-factory', 'installer.py').HookInstaller()
        self.settings = self.tmp / '.claude' / 'settings.json'
        self.inst.project_settings_path = self.settings

    def _hook_dir(self, command='black {file}'):
        d = self.tmp / 'my-hook'
        d.mkdir(exist_ok=True)
        (d / 'hook.json').write_text(json.dumps({'PostToolUse': [
            {'matcher': {'tool_names': ['Edit']}, 'hooks': [{'type': 'command', 'command': command}]}]}))
        return d

    def test_a01_09_replacing_existing_hook_works(self):
        d = self._hook_dir()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(self.inst.install_hook(str(d), 'project'))
            with mock.patch('builtins.input', return_value='y'):
                ok = self.inst.install_hook(str(d), 'project')
        self.assertTrue(ok)
        hooks = json.loads(self.settings.read_text())['hooks']['PostToolUse']
        self.assertEqual(len(hooks), 1)

    def test_a01_10_backup_rotation_keeps_newest_names(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('{}')
        names = [f'settings.json.backup.2026010{i}_000000' for i in range(1, 8)]
        for n in names:
            p = self.settings.parent / n
            p.write_text('{}')
            os.utime(p, (1000, 1000))            # copy2 gives backups of an unchanged file equal mtimes
        with contextlib.redirect_stdout(io.StringIO()):
            self.inst._cleanup_old_backups(self.settings)
        left = sorted(p.name for p in self.settings.parent.glob('settings.json.backup.*'))
        self.assertEqual(left, names[-5:])

    def test_a01_11_missing_hook_does_not_leave_a_backup(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({'hooks': {}}))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(self.inst.uninstall_hook('nothing-here', 'project'))
        self.assertEqual(list(self.settings.parent.glob('settings.json.backup.*')), [])

    def test_a01_12_bad_level_is_a_clean_error(self):
        r = subprocess.run([PY, str(GEN / 'hook-factory' / 'installer.py'), 'list', 'bogus'],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 1)
        self.assertNotIn('Traceback', r.stderr)
        self.assertIn("Invalid level 'bogus'", r.stdout)

    def test_a01_13_short_command_has_no_ellipsis(self):
        proj = self.tmp / 'proj'
        (proj / '.claude').mkdir(parents=True)
        (proj / '.claude' / 'settings.json').write_text(json.dumps({'hooks': {'Stop': [
            {'matcher': {}, 'hooks': [{'type': 'command', 'command': 'echo hi'}]}]}}))
        r = subprocess.run([PY, str(GEN / 'hook-factory' / 'installer.py'), 'list', 'project'], cwd=str(proj),
                           capture_output=True, text=True, encoding='utf-8')
        self.assertIn('Command: echo hi\n', r.stdout, r.stdout + r.stderr)


class TestHookValidator(TmpCase):
    def setUp(self):
        super().setUp()
        self.v = load('hook-factory', 'validator.py').HookValidator()

    @staticmethod
    def cfg(cmd, timeout=5, meta=None):
        c = {'matcher': {'tool_names': ['Edit']},
             'hooks': [{'type': 'command', 'command': cmd, 'timeout': timeout}]}
        if meta:
            c['_metadata'] = {'event_type': meta}
        return c

    def test_a01_14_malformed_hooks_are_reported_not_raised(self):
        res = self.v.validate_hook({'matcher': {}, 'hooks': ['not-an-object', 5]})
        self.assertFalse(res.is_valid)
        res = self.v.validate_hook(self.cfg('x || true', timeout='30'))
        self.assertFalse(res.is_valid)
        self.assertTrue(any('timeout must be a number' in i.message for i in res.issues))

    def test_a01_15_metadata_event_wins_over_words_in_text(self):
        # a UserPromptSubmit hook whose command mentions "Stop" was judged by the Stop rules
        res = self.v.validate_hook(self.cfg('echo "Stop" > out.txt || true', timeout=3, meta='UserPromptSubmit'))
        self.assertIn('UserPromptSubmit hook cannot modify files', ' '.join(i.message for i in res.issues))

    def test_a01_16_redirect_in_prompt_hook_detected(self):
        res = self.v.validate_hook(self.cfg('date > /tmp/x || true', timeout=3, meta='UserPromptSubmit'))
        self.assertTrue(any('cannot modify files' in i.message for i in res.issues))
        ok = self.v.validate_hook(self.cfg('date 2>/dev/null || true', timeout=3, meta='UserPromptSubmit'))
        self.assertFalse(any('cannot modify files' in i.message for i in ok.issues))

    def test_a01_17_quoted_variable_not_flagged(self):
        issues = self.v._validate_unix_commands('echo "$HOME"')
        self.assertFalse(any('Unquoted variable' in i.message for i in issues))
        issues = self.v._validate_unix_commands('echo $HOME')
        self.assertTrue(any('Unquoted variable' in i.message for i in issues))

    def test_a01_18_apostrophe_inside_double_quotes_is_fine(self):
        for cmd in ['echo "don\'t panic" || true', 'echo ok # it\'s a comment', 'echo it\\\'s']:
            msgs = [i.message for i in self.v._validate_unix_commands(cmd)]
            self.assertFalse(any('Unclosed' in m for m in msgs), (cmd, msgs))
        msgs = [i.message for i in self.v._validate_unix_commands("echo 'oops")]
        self.assertTrue(any('Unclosed single quote' in m for m in msgs))

    def test_a01_19_rm_warning_once(self):
        issues = self.v._validate_unix_commands('rm -rf a && rm -rf b && rm -rf c')
        self.assertEqual(sum('Potentially destructive command: rm' in i.message for i in issues), 1)

    def test_a01_20_validate_file_reads_utf8(self):
        hooks = self.tmp / 'generated-hooks'
        hooks.mkdir()
        (hooks / 'h.json').write_text(json.dumps(self.cfg('echo "✅ ok" || true', meta='PostToolUse'),
                                                 ensure_ascii=False), encoding='utf-8')
        code = ('import validator as v; r = v.validate_hook_file("generated-hooks/h.json");'
                'print(r.is_valid, [i.message for i in r.errors])')
        r = run_py(code, self.tmp, dict(C_LOCALE, PYTHONPATH=str(GEN / 'hook-factory')))
        self.assertIn('True []', r.stdout, r.stdout + r.stderr)


class TestHookGeneratorAndFactory(TmpCase):
    def setUp(self):
        super().setUp()
        self.gmod = load('hook-factory', 'generator.py')
        self.fmod = load('hook-factory', 'hook_factory.py')

    def test_a01_21_language_words_not_substrings(self):
        for request, lang in [('format my django app code', 'python'),   # "go" in django
                              ('format my tests', 'python'),              # "ts" in tests
                              ('format my go files', 'go'),
                              ('format .ts files', 'typescript')]:
            pkg = self.gmod.generate_hook_from_request(request)
            self.assertEqual(json.loads(pkg.hook_json)['_metadata']['language'], lang, request)

    def test_a01_22_readme_points_at_the_installer(self):
        pkg = self.gmod.HookGenerator().generate_hook(self.gmod.HookRequirements(
            template_name='post_tool_use_format', language='python'))
        self.assertNotIn('coming soon', pkg.readme_md)
        self.assertIn('installer.py install generated-hooks/' + pkg.hook_name, pkg.readme_md)

    def test_a01_23_language_with_capitals_or_symbols(self):
        gen = self.gmod.HookGenerator()
        for lang in ('Python', 'C++', 'Objective C'):
            pkg = gen.generate_hook(self.gmod.HookRequirements(template_name='post_tool_use_format', language=lang))
            self.assertRegex(pkg.hook_name, r'^[a-z0-9-]+$')

    def test_a01_24_creating_factory_makes_no_directory(self):
        root = self.tmp / 'nope'
        self.fmod.HookFactory(project_root=str(root))        # used to raise FileNotFoundError
        root.mkdir()
        self.fmod.HookFactory(project_root=str(root))
        self.assertFalse((root / 'generated-hooks').exists())

    def test_a01_25_files_are_written_as_utf8(self):
        r = run_py(
            "import hook_factory as h; f = h.HookFactory(project_root='.');"
            "print(f.create_hook_from_template('post_tool_use_format', 'python', 'x-hook') is not None)",
            self.tmp, dict(C_LOCALE, PYTHONPATH=str(GEN / 'hook-factory'), PYTHONIOENCODING='utf-8'))
        self.assertTrue(r.stdout.rstrip().endswith('True'), r.stdout[-300:] + r.stderr[-300:])
        self.assertTrue((self.tmp / 'generated-hooks' / 'x-hook' / 'README.md').exists())

    def test_a01_26_every_event_maps_to_a_real_template(self):
        templates = json.loads((GEN / 'hook-factory' / 'templates.json').read_text(encoding='utf-8'))
        for event in ['PostToolUse', 'SubagentStop', 'SessionStart', 'PreToolUse', 'UserPromptSubmit',
                      'Stop', 'PrePush']:
            self.assertIn(self.fmod._get_template_for_event(event), templates, event)

    def test_a01_27_interactive_hook_name_is_snake_case(self):
        answers = iter(['1', '', '', '', '', '', '', 'y'])      # PostToolUse + defaults, confirm
        factory = self.fmod.HookFactory(project_root=str(self.tmp))
        with mock.patch('builtins.input', lambda *a: next(answers)), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.fmod.interactive_mode(factory), 0)
        names = sorted(p.name for p in (self.tmp / 'generated-hooks').iterdir())
        self.assertEqual(names, ['post_tool_use-python'])


# --------------------------------------------------------------------------- prompt-factory
class TestPromptFactory(TmpCase):
    def setUp(self):
        super().setUp()
        self.gen = load('prompt-factory', 'scripts/generate_prompt.py')
        self.batch = load('prompt-factory', 'scripts/batch_generator.py')
        self.optimizer = load('prompt-factory', 'scripts/optimizer.py')

    def test_a01_28_role_with_slash_is_a_valid_filename(self):
        out = self.tmp / 'out'
        out.mkdir()
        res = self.batch.BatchGenerator(1).generate_single(
            {'name': 'ux', 'role': 'UX/UI Designer'}, 'claude', 'core', out)
        self.assertEqual(res['status'], 'success', res)
        self.assertEqual([p.name for p in out.iterdir()], ['ux-ux-ui-designer.md'])
        res = self.batch.BatchGenerator(1).generate_single({'name': 'e', 'role': ''}, 'claude', 'core', out)
        self.assertEqual(res['status'], 'success', res)

    def test_a01_29_empty_batch_report(self):
        summary = {'total': 0, 'successful': 0, 'failed': 0, 'output_dir': 'x',
                   'generated_at': 'now', 'results': []}
        report = self.batch.create_summary_report(summary, self.tmp)
        self.assertIn('Success Rate:** 0.0%', report.read_text(encoding='utf-8'))

    def _validate_dir(self):
        return subprocess.run([PY, str(GEN / 'prompt-factory/scripts/validator.py'), '--dir', str(self.tmp)],
                              capture_output=True, text=True, encoding='utf-8')

    def test_a01_30_validator_dir_ignores_generated_reports(self):
        doc = self.gen.create_markdown_document(
            self.gen.PromptGenerator().generate({'role': 'Dev', 'domain': 'x'}, 'claude'), 'core')
        (self.tmp / 'a.md').write_text(doc, encoding='utf-8')
        (self.tmp / 'batch-generation-report.md').write_text('# Batch Generation Report\n', encoding='utf-8')
        (self.tmp / 'a-validation-report.md').write_text('# r\n', encoding='utf-8')
        r = self._validate_dir()
        self.assertIn('Total: 1\n', r.stdout, r.stdout + r.stderr)

    def test_a01_31_validator_empty_dir_does_not_divide_by_zero(self):
        r = self._validate_dir()
        self.assertNotIn('ZeroDivisionError', r.stderr)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])

    def test_a01_32_optimizer_report_claims_only_real_changes(self):
        text = '# Role\nFinal prompt with workflow and example.\n'
        _, report = self.optimizer.PromptOptimizer().optimize(text)
        self.assertEqual(report['optimizations_applied'], [])
        many = text + ''.join(f'## Example {i}\ntext\n' for i in range(5))
        _, report = self.optimizer.PromptOptimizer().optimize(many)
        self.assertFalse([o for o in report['optimizations_applied'] if o.startswith('Consolidated examples')])

    def test_a01_33_missing_role_and_domain_are_not_printed_as_none(self):
        result = self.gen.PromptGenerator().generate({'goal': 'g'}, 'claude')
        doc = self.gen.create_markdown_document(result, 'core')
        self.assertNotIn('None', doc)
        self.assertIn('# Expert AI Assistant Mega-Prompt', doc)

    def test_a01_34_scripts_write_utf8(self):
        resp = self.tmp / 'r.json'
        resp.write_text(json.dumps({'role': 'Dev ✅', 'goal': 'g'}), encoding='utf-8')
        out = self.tmp / 'o.md'
        r = subprocess.run([PY, str(GEN / 'prompt-factory/scripts/generate_prompt.py'), '--responses', str(resp),
                            '--format', 'claude', '--output', str(out)], capture_output=True, text=True,
                           encoding='utf-8', env=dict(os.environ, **C_LOCALE, PYTHONIOENCODING='utf-8'))
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertIn('Dev ✅', out.read_text(encoding='utf-8'))


# --------------------------------------------------------------------------- repo-changelog
class TestGitAnalyzer(TmpCase):
    def setUp(self):
        super().setUp()
        self.ga = load('repo-changelog', 'git_analyzer.py')
        self.repo = make_repo(self.tmp / 'repo')

    def _commit(self, name, text, msg):
        (self.repo / name).write_text(text, encoding='utf-8')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', msg)
        return git(self.repo, 'rev-parse', 'HEAD').strip()

    def test_a01_35_removed_sql_comment_and_added_plusplus_are_counted(self):
        self._commit('a.sql', '-- old comment\nSELECT 1;\n', 'one')
        h = self._commit('a.sql', '++i;\nSELECT 1;\n', 'two')
        d = self.ga.GitAnalyzer(str(self.repo)).get_commit_diff(h)
        self.assertEqual((d['additions'], d['deletions']), (1, 1))

    def test_a01_36_ssh_and_scp_remote_urls_become_https(self):
        a = self.ga.GitAnalyzer(str(self.repo))
        self.assertEqual(a._normalize_remote_url('git@github.com:u/r.git'), 'https://github.com/u/r')
        self.assertEqual(a._normalize_remote_url('ssh://git@github.com/u/r.git'), 'https://github.com/u/r')
        self.assertEqual(a._normalize_remote_url('ssh://git@github.com:2222/u/r.git'), 'https://github.com/u/r')
        self.assertEqual(a._normalize_remote_url('git@git.example.net:team/app.git'),
                         'https://git.example.net/team/app')
        self.assertEqual(a._normalize_remote_url('https://github.com/u/r.git'), 'https://github.com/u/r')

    def test_a01_37_one_git_call_per_commit_less(self):
        for i in range(4):
            self._commit(f'f{i}.txt', 'x', f'feat: thing {i}\n\nBody {i}')
        a = self.ga.GitAnalyzer(str(self.repo))
        calls = []
        real = a._run_git
        a._run_git = lambda args, timeout=60: (calls.append(args[0:2]), real(args, timeout))[1]
        commits = a.get_last_commits(10)
        self.assertEqual(len(commits), 4)
        self.assertEqual(commits[0]['body'], 'Body 3')
        self.assertEqual([c for c in calls if c == ['log', '-1']], [])
        self.assertEqual(len(calls), 1 + 2 * 4)          # one log, then diff-tree + show per commit (was 1 + 3 * 4)

    def test_a01_38_pipe_in_author_or_subject(self):
        (self.repo / 'a').write_text('x')
        git(self.repo, 'add', '.')
        subprocess.run(['git', '-c', 'user.name=A|B', '-c', 'user.email=t@e.x', 'commit', '-q', '-m', 'fix: a | b'],
                       cwd=str(self.repo), check=True)
        c = self.ga.GitAnalyzer(str(self.repo)).get_recent_commits(5)
        self.assertEqual((c[0]['author'], c[0]['subject']), ('A|B', 'fix: a | b'))

    def test_a01_39_non_ascii_history_under_c_locale(self):
        self._commit('a.txt', 'x', 'feat: café menu')
        code = ("import git_analyzer as g; a = g.GitAnalyzer('.'); c = a.get_last_commits(5);"
                "print(len(c), c[0]['subject'].encode('ascii','backslashreplace').decode())")
        r = run_py(code, self.repo, dict(C_LOCALE, PYTHONPATH=str(GEN / 'repo-changelog')))
        self.assertTrue(r.stdout.startswith('1 feat: caf'), r.stdout + r.stderr[-300:])


class TestConsolidator(unittest.TestCase):
    def setUp(self):
        self.mod = load('repo-changelog', 'change_consolidator.py')
        self.c = self.mod.ChangeConsolidator()

    def test_a01_40_merge_similar_skips_pairs_that_cannot_match(self):
        changes = [{'description': f'{w} shipping label printing', 'category': 'feature'}
                   for w in ('Added', 'Updated', 'Improved')]
        rnd = random.Random(7)
        changes += [{'description': ''.join(rnd.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(30)),
                     'category': 'feature'} for _ in range(40)]
        with mock.patch.object(self.c, '_calculate_similarity', wraps=self.c._calculate_similarity) as sim:
            self.c._merge_similar(changes)
        pairs = len(changes) * (len(changes) - 1) // 2
        self.assertLess(sim.call_count, pairs // 4, (sim.call_count, pairs))
        self.assertEqual(len(self.c._merge_similar(changes[:3])), 1)       # similar ones still merge

    def test_a01_41_reverse_check_normalizes_each_description_once(self):
        changes = [{'description': f'Enabled setting number {i}', 'category': 'change'} for i in range(60)]
        with mock.patch.object(self.c, '_normalize_description', wraps=self.c._normalize_description) as norm:
            self.c._remove_flipflops_logic(changes, None, None)
        self.assertLess(norm.call_count, 60 * 8, norm.call_count)       # was ~ 60 * 60 * 2

    def test_a01_42_security_and_dependency_sort_before_other(self):
        changes = [{'description': 'Other thing here', 'category': 'other'},
                   {'description': 'Patched login hole', 'category': 'security'},
                   {'description': 'Bumped library', 'category': 'dependency'},
                   {'description': 'Added export', 'category': 'feature'}]
        order = [c['category'] for c in self.c._sort_changes(changes)]
        self.assertEqual(order, ['security', 'feature', 'dependency', 'other'])


class TestFormatter(unittest.TestCase):
    def setUp(self):
        self.f = load('repo-changelog', 'changelog_formatter.py').ChangelogFormatter()

    def test_a01_43_numbers_and_plain_words_are_not_git_hashes(self):
        out = self.f._remove_technical_artifacts('Handles 2000000 rows and a defaced banner, fixed in abc1234567')
        self.assertIn('2000000', out)
        self.assertIn('defaced', out)
        self.assertNotIn('abc1234567', out)

    def test_a01_44_no_empty_bullet(self):
        self.assertEqual(self.f._format_bullet_point({'description': 'https://example.com/x'}), '')
        self.assertEqual(self.f._format_bullet_point({'description': '/src/app.py'}), '')

    def test_a01_56_url_is_removed_whole(self):
        out = self.f._remove_technical_artifacts('See https://example.com/docs for details')
        self.assertEqual(out, 'See for details')

    def test_a01_45_summary_plurals(self):
        one = self.f.format_changelog({'feature': [{'description': 'Added export'}]}, audience='executives',
                                      stats={'total_commits': 1, 'total_changes': 1})
        self.assertIn('*1 change from 1 commit*', one)
        many = self.f.format_changelog({'feature': [{'description': 'Added export'}]}, audience='executives',
                                       stats={'total_commits': 3, 'total_changes': 2})
        self.assertIn('*2 changes from 3 commits*', many)

    def test_a01_46_term_replacement_keeps_capital_first_letter(self):
        bullet = self.f._format_bullet_point({'description': 'API responses are faster'}, 'end-users')
        self.assertEqual(bullet, '- Service responses are faster')


class TestAudienceProfiles(unittest.TestCase):
    def test_a01_47_directory_patterns_match_whole_segments(self):
        mod = load('repo-changelog', 'audience_profiles.py')
        self.assertFalse(mod.is_internal_path('docs/latest/guide.md'))      # "latest/" contains "test/"
        self.assertFalse(mod.is_internal_path('src/rebuild/x.py'))
        self.assertTrue(mod.is_internal_path('src/test/x.py'))
        self.assertTrue(mod.is_internal_path('tests\\x.py'))
        self.assertTrue(mod.is_user_facing_path('src/ui/main.py'))


class TestDiffParser(unittest.TestCase):
    def setUp(self):
        self.p = load('repo-changelog', 'diff_parser.py').DiffParser()

    def test_a01_48_top_level_test_and_build_dirs_are_ignored(self):
        for path in ['tests/helpers.py', 'dist/app.js', 'vendor/lib/x.js', 'node_modules/a/b.js', 'spec/x.rb']:
            self.assertTrue(self.p._should_ignore_file(path), path)
        self.assertFalse(self.p._should_ignore_file('src/app.py'))
        self.assertFalse(self.p._should_ignore_file('contest/page.html'))

    def test_a01_49_humanize_keeps_whole_words(self):
        self.assertEqual(self.p._humanize_description('optimized checkout'), 'Improved speed of checkout')
        self.assertEqual(self.p._humanize_description('implicit rules'), 'Implicit rules')
        self.assertEqual(self.p._humanize_description('implement export'), 'Added export')

    def test_a01_50_subject_cleanup_keeps_words_and_standards(self):
        d = self.p._interpret_commit_message('Fix crash (#123) on startup')['description']
        self.assertEqual(d, 'Fix crash on startup')
        d = self.p._interpret_commit_message('Add UTF-8 support for exports')['description']
        self.assertIn('UTF-8', d)
        d = self.p._interpret_commit_message('PROJ-42 Add export button')['description']
        self.assertNotIn('PROJ-42', d)

    def test_a01_51_keywords_are_whole_words(self):
        self.assertEqual(self.p._categorize_from_message('Resolve address lookup crash'), 'bugfix')
        self.assertEqual(self.p._categorize_from_message('Renewed certificates for staging'), 'other')
        self.assertEqual(self.p._categorize_from_message('Added export button'), 'feature')
        self.assertEqual(self.p._categorize_from_message('Bumped dependencies'), 'dependency')

    def test_a01_52_added_line_starting_with_plusplus_is_kept(self):
        diff = 'diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-x\n+++Welcome back to the store\n'
        self.assertEqual(self.p._extract_additions(diff), ['++Welcome back to the store'])


class TestGenerateChangelog(TmpCase):
    def setUp(self):
        super().setUp()
        self.mod = load('repo-changelog', 'generate_changelog.py')

    def test_a01_53_ai_called_once_per_commit(self):
        gen = self.mod.ChangelogGenerator.__new__(self.mod.ChangelogGenerator)
        calls = []
        gen.audience = 'developers'
        gen.ai_enabled = True
        gen.ai_interpreter = mock.Mock(interpret_commit=lambda c: calls.append(c) or {
            'description': 'AI text', 'confidence': 'high', 'category': 'feature'})
        gen.diff_parser = mock.Mock(parse_diff=lambda *a: [
            {'description': f'Changed thing {i}', 'category': 'change', 'source': 'diff_analysis',
             'confidence': 'high'} for i in range(5)])
        gen.breaking_detector = mock.Mock(detect=lambda *a: [])
        gen.consolidator = mock.Mock(consolidate=lambda ch: ch, group_by_category=lambda ch, audience=None: {})
        gen._get_commits = lambda *a: [{'hash': 'h', 'subject': 's', 'diff': '', 'files_changed': [], 'body': ''}]
        gen.generate({'type': 'last', 'count': 1})
        self.assertEqual(len(calls), 1)

    def test_a01_54_stdout_mode_prints_only_the_changelog(self):
        repo = make_repo(self.tmp / 'r')
        (repo / 'a.txt').write_text('x')
        git(repo, 'add', '.')
        git(repo, 'commit', '-q', '-m', 'feat: add dark theme toggle for reports')
        env = {k: v for k, v in os.environ.items() if not k.endswith('_API_KEY')}
        env['HOME'] = str(self.tmp)
        r = subprocess.run([PY, str(GEN / 'repo-changelog/generate_changelog.py'), '--repo', str(repo),
                            '--last', '1', '--stdout', '--format', 'simple', '--audience', 'developers'], capture_output=True, text=True,
                           encoding='utf-8', env=env, stdin=subprocess.DEVNULL, cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        self.assertNotIn('AI Interpretation is not configured', r.stdout)
        self.assertIn('dark theme', r.stdout.lower())

    def test_a01_55_found_line_plurals(self):
        for base in (GEN, CLAUDE):
            src = (base / 'repo-changelog' / 'generate_changelog.py').read_text(encoding='utf-8')
            self.assertNotIn("changes from {stats['total_commits']} commits", src)


class TestMirrors(unittest.TestCase):
    def test_mirrored_skills_stay_identical(self):
        for skill in ('agent-factory', 'hook-factory', 'prompt-factory', 'slash-command-factory'):
            r = subprocess.run(['diff', '-rq', '-x', '__pycache__', '-x', '.claude', str(GEN / skill), str(CLAUDE / skill)],
                               capture_output=True, text=True)
            self.assertEqual(r.stdout, '', skill)
        for rel in ('git_analyzer.py', 'config_loader.py'):
            self.assertEqual((GEN / 'repo-changelog' / rel).read_bytes(),
                             (CLAUDE / 'repo-changelog' / rel).read_bytes(), rel)


class TestFixRound1(TmpCase):
    def test_noun_forms_still_categorize(self):
        for base in (GEN, CLAUDE):
            dp = load('repo-changelog', 'diff_parser.py', base).DiffParser()
            for msg, cat in [('Improvements to login', 'enhancement'), ('Enhancements for reports', 'enhancement'),
                             ('Additions to the menu', 'feature'), ('Implementation of cache', 'feature')]:
                self.assertEqual(dp._categorize_from_message(msg), cat, (base, msg))
            self.assertEqual(dp._categorize_from_message('Address lookup tweak'), 'other')

    def test_validator_keeps_prompt_named_analysis(self):
        for base in (GEN, CLAUDE):
            d = self.tmp / base.name
            d.mkdir()
            (d / 'market-analysis.md').write_text('# Role\nYou are an analyst.\n', encoding='utf-8')
            r = subprocess.run([PY, str(base / 'prompt-factory/scripts/validator.py'), '--dir', str(d)],
                               capture_output=True, text=True, encoding='utf-8')
            self.assertIn('Validating 1 prompts', r.stdout, r.stdout + r.stderr)
            (d / 'market.md').write_text('# Role\nYou are an analyst.\n', encoding='utf-8')
            r = subprocess.run([PY, str(base / 'prompt-factory/scripts/validator.py'), '--dir', str(d)],
                               capture_output=True, text=True, encoding='utf-8')
            self.assertIn('Validating 1 prompts', r.stdout, r.stdout + r.stderr)

    def test_combined_merge_diff_headers_not_counted(self):
        diff = 'diff --cc f\nindex 1,2..3\n--- a/f\n+++ b/f\n@@@ -1,1 -1,1 +1,1 @@@\n-old\n+new\n'
        for base in (GEN, CLAUDE):
            ga = load('repo-changelog', 'git_analyzer.py', base)
            obj = ga.GitAnalyzer.__new__(ga.GitAnalyzer)
            self.assertEqual(obj._count_diff_lines(diff, '+'), 1, base)
            self.assertEqual(obj._count_diff_lines(diff, '-'), 1, base)


if __name__ == '__main__':
    unittest.main()
