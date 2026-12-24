"""Give the trained Phi instance a file goal in its dedicated text-file workspace."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from psyche.persistence import PsycheDatabase
from psyche.text_file_learning import SKILL_ID, TextFileGoal, TextFileSkill
from psyche.tool_learner import RestrictedToolRunner, SkillStore
from tools.phi_experiment_record import ExperimentRecord, RESIDENT
from tools.text_file_cli import initialize_root


class RecordedRunner(RestrictedToolRunner):
    def __init__(self, memory, run_id):
        super().__init__(max_steps=32, preserve_output=True)
        self.memory, self.run_id = memory, run_id

    def run(self, args, cwd=None):
        started = self.memory.append('准备调用文本文件接口。', 'command_requested', actor='phi',
                                     run=self.run_id, details={'argv':args})
        try:
            step = super().run(args, cwd)
        except Exception as error:
            self.memory.append(str(error), 'command_error', actor='tool', run=self.run_id,
                               details={'request':started, 'type':type(error).__name__})
            raise
        self.memory.append(f'命令结束，退出码 {step.exit_code}。', 'command_receipt', actor='tool',
                           run=self.run_id, details={'request':started, **asdict(step)})
        return step


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', type=Path, default=RESIDENT, help='defaults to the resident Phi instance')
    parser.add_argument('name', nargs='?', help='single .txt filename')
    goal = parser.add_mutually_exclusive_group(required=True)
    goal.add_argument('--read', action='store_true', help='return the exact text')
    goal.add_argument('--text', help='make the contents equal to this string')
    goal.add_argument('--absent', action='store_true', help='make this workspace file absent')
    goal.add_argument('--train', action='store_true', help='learn and verify the CLI in this instance')
    args = parser.parse_args()
    if args.train == (args.name is not None):
        parser.error('supply a filename for file goals, or use --train without a filename')
    instance = args.instance.resolve(strict=True)
    database = instance / 'db/psyche_history.db'
    if not database.is_file():
        parser.error('this instance has no skill database')
    db = PsycheDatabase(str(database))
    try:
        memory = ExperimentRecord(db)
        action = 'train' if args.train else 'read' if args.read else 'absent' if args.absent else 'set_content'
        run = memory.append('文本文件工单 ' + action + (' ' + args.name if args.name else ''),
                            'job_requested', details={'action':action, 'name':args.name, 'text':args.text})
        workspace = instance / 'workspace' / 'text-file-desk'
        try:
            manifest = SkillStore(db).get_skill(SKILL_ID)
            if args.train and manifest is not None:
                raise ValueError('a file skill already exists in this instance')
            if not args.train and (not manifest or manifest.status != 'active'):
                raise ValueError('this instance has not passed the file training')
            initialize_root(workspace)
            skill = TextFileSkill(db, workspace, runner=RecordedRunner(memory, run))
            if args.train:
                receipt = skill.train(Path(__file__).with_name('text_file_cli.py')).to_dict()
                ok = receipt['status'] == 'active'
            else:
                desired = None if args.read else not args.absent
                receipt = skill.achieve(TextFileGoal(args.name, desired, args.text))
                ok = receipt['verified']
        except Exception as error:
            memory.append(str(error), 'job_error', actor='tool', run=run, details={'type':type(error).__name__})
            parser.exit(1, str(error) + '\n')
        memory.append('工单已核验。' if ok else '工单未通过核验。', 'job_result', actor='tool', run=run,
                      details={'verified':ok, 'evidence_id':receipt.get('evidence_id'),
                               'selected_change':receipt.get('selected_change')})
        print(json.dumps({**receipt, 'experiment_run_id':run}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    finally:
        db.close()


if __name__ == '__main__':
    raise SystemExit(main())
