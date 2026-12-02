"""Print non-secret monitoring counters for the current deployment."""
import json
import os
from pathlib import Path

import accounts
import jobs
import ranks
import shared_cache


def main():
    directory=Path(os.getenv('REPOLENS_DATA',str(Path.home()/'.repolens')))
    accounts.init(directory)
    ranks.init(directory)
    jobs.init()
    output={'tasks':jobs.metrics(),'scheduler':ranks.scheduler_metrics()}
    try:
        output['cache']=shared_cache.metrics()
    except Exception as error:
        output['cache']={'available':False,'errorType':type(error).__name__}
    print(json.dumps(output,ensure_ascii=False,default=str))


if __name__=='__main__':
    main()
