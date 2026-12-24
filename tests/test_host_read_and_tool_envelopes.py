"""Authorized local reads and actionable tool-envelope validation; no provider calls."""
import json
from pathlib import Path
import tempfile
import unittest

from computer_runtime.filesystem import FilesystemBackend, FileSandboxError
from psyche.background_tools import parse_tool_request, run_background_tool


class HostReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root/'workspace'
        self.external = self.root/'应用 配置'
        self.external.mkdir()
        self.file = self.external/'onebot-example.json'
        self.file.write_text('{"port":3000}', encoding='utf-8')
        self.fs = FilesystemBackend(self.workspace, allow_host_read=True)

    def test_authorized_absolute_read_list_search_stat_and_hash(self):
        self.assertIn('3000',self.fs.read_file(str(self.file))['content'])
        self.assertEqual(self.fs.list_dir(str(self.external))['count'],1)
        self.assertTrue(self.fs.stat_path(str(self.file))['is_file'])
        self.assertEqual(len(self.fs.hash_file(str(self.file))['sha256']),64)
        match = self.fs.search('onebot',str(self.external))['matches'][0]
        self.assertEqual(Path(match['path']),self.file)
        self.assertEqual(self.fs.search('3000',str(self.external),mode='text')['count'],1)

    def test_strict_mode_remains_workspace_scoped(self):
        strict = FilesystemBackend(self.workspace)
        with self.assertRaises(FileSandboxError):strict.read_file(str(self.file))

    def test_host_read_does_not_authorize_write_delete_move_or_copy_source(self):
        for operation in (lambda:self.fs.write_file(str(self.file),'changed'),
                          lambda:self.fs.delete(str(self.file)),
                          lambda:self.fs.move(str(self.file),'moved.json'),
                          lambda:self.fs.copy(str(self.file),'copy.json')):
            with self.assertRaises(FileSandboxError):operation()
        self.assertEqual(self.file.read_text(encoding='utf-8'),'{"port":3000}')

    def test_definitions_explain_available_absolute_reads(self):
        tools={t.name:t for t in self.fs.get_tool_definitions()}
        self.assertIn('本机绝对路径',tools['file.search'].parameters['properties']['path']['description'])
        self.assertNotIn('本机绝对路径',tools['file.write'].description)

    def test_local_relative_and_absolute_paths_return_consistent_paths(self):
        self.fs.write_file('local.txt','local')
        self.assertEqual(self.fs.read_file(str(self.workspace/'local.txt'))['path'],'local.txt')
        self.assertEqual(self.fs.read_file('local.txt')['content'],'local')


class ToolEnvelopeTests(unittest.TestCase):
    def test_unambiguous_json_and_flat_envelopes_keep_exact_command(self):
        request={'tool_name':'terminal.run','params':{'command':'Get-Process','shell':'powershell'}}
        for proposal in ({'action':'request_tool','tool_request':request},
                         {'action':'request_tool','tool_request':json.dumps(request)},
                         {'action':'request_tool',**request},
                         {'action':'request_tool','tool_request':{'tool':'terminal.run','arguments':json.dumps(request['params'])}}):
            actual=parse_tool_request(proposal)
            self.assertEqual(actual.tool_name,'terminal.run')
            self.assertEqual(actual.params,request['params'])

    def test_conflicts_are_rejected_without_executing_a_tool(self):
        with self.assertRaises(ValueError):parse_tool_request({'tool_request':{
            'tool_name':'file.read','name':'file.delete','params':{'path':'fixture'}}})

    def test_invalid_shape_has_specific_feedback_without_secret_values(self):
        result=run_background_tool(None,None,{'tool_request':{
            'tool_name':'file.read','params':['secret-fixture-value']}},0,None)
        self.assertEqual(result['result']['error'],'invalid_tool_request')
        self.assertEqual(result['result']['classification'],'request_format_error_not_permission_denied')
        self.assertTrue(result['result']['validation_errors'])
        self.assertNotIn('secret-fixture-value',json.dumps(result))

    def test_empty_request_cannot_invent_a_tool(self):
        result=run_background_tool(None,None,{'action':'request_tool'},0,None)
        self.assertFalse(result['success'])
        self.assertIn('tool_request',result['result']['expected'])
