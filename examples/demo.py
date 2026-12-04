"""Run a synthetic end-to-end exercise in a temporary workspace."""
from pathlib import Path
import shutil
import tempfile
from research_orchestrator.cli import main

BASE = Path(__file__).resolve().parent


def run():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def call(*args, expected=0):
            code = main(['--root',tmp,*args])
            if code != expected: raise RuntimeError(f'Unexpected exit status: {code}')
        call('init')
        call('task','create','SUM-1','--title','Synthetic sum','--project','Demo','--objective','Sum 3,4,5','--acceptance','Correct sum and review')
        call('prompt','save','SUM-1','--file',str(BASE/'prompt.txt'),'--author','planner')
        call('task','start','SUM-1','--agent','agent-a')
        call('handoff','save','SUM-1','--file',str(BASE/'handoff-waiting.json'))
        call('weekly-report')
        call('resume','SUM-1')
        call('task','start','SUM-1','--agent','agent-b')
        call('handoff','save','SUM-1','--file',str(BASE/'handoff-review.json'))
        call('approve','SUM-1','--handoff-id','2','--researcher','demo-human','--note','Premature approval',expected=2)
        # Actual toy arithmetic; labels below are simulated, not independent human reviewers.
        assert sum([3,4,5]) == 12
        call('verify','SUM-1','--handoff-id','2','--reviewer','demo-reviewer','--decision','pass','--note','Synthetic arithmetic check')
        call('approve','SUM-1','--handoff-id','2','--researcher','demo-human','--note','Simulated approval')
        call('status')
        shutil.copytree(BASE/'researchproof',root/'proof')
        ledger = root/'proof'/'claims.json'
        assert main(['proof','audit',str(ledger)]) == 1
        assert main(['proof','record',str(ledger),'C1','--reviewer','demo-reviewer','--kind','human','--decision','pass','--note','Synthetic exercise; simulated label']) == 0
        assert main(['proof','audit',str(ledger),'--require-human']) == 0
        (root/'proof'/'evidence'/'observations.csv').write_text('value\n3\n4\n6\n')
        assert main(['proof','audit',str(ledger),'--require-human']) == 1
        print('End-to-end synthetic demo passed.')

if __name__ == '__main__': run()
