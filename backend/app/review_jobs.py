"""Single-process personal utility jobs. Keep one worker/replica; restart clears cache."""
import copy
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from uuid import uuid4
from urllib.parse import urlparse

from fastapi import HTTPException
from .reddit_recap import is_reddit_thread_url
from .review import review_thread

jobs = {}
lock = Lock()
executor = ThreadPoolExecutor(max_workers=1)
logger = logging.getLogger(__name__)


def run(job_id, url):
    def update(**fields):
        with lock:
            jobs[job_id].update(copy.deepcopy(fields), updated=time.time())
    try:
        update(status='running', stage='Loading Reddit thread')
        result = review_thread(url, update)
        update(status='completed', phase='finished', stage='Finished', analyzed=result['count'],
               completed_windows=result['windows'] if not result['incomplete'] else jobs[job_id].get('completed_windows', 0),
               finished=time.time(), result=result)
    except HTTPException as exc:
        update(status='failed', error=exc.detail)
    except (Exception, SystemExit):
        logger.exception('Review job failed')
        update(status='failed', error='Review failed unexpectedly. Check backend logs.')


def start(url):
    if not is_reddit_thread_url(url):
        raise HTTPException(400, 'Enter a Reddit thread URL.')
    if not os.getenv('OPENAI_API_KEY', '').strip():
        raise HTTPException(503, 'Set OPENAI_API_KEY in the backend .env to enable reviews.')
    parsed = urlparse(url)
    post_id = parsed.path.strip('/').split('/')[0] if parsed.hostname == 'redd.it' else parsed.path.split('/')[4]
    url = f'https://redd.it/{post_id.lower()}'
    with lock:
        for key in list(jobs):
            if jobs[key]['status'] in ('completed', 'failed') and time.time()-jobs[key]['created']>86400:
                del jobs[key]
        for job in jobs.values():
            if job['url'] == url and (job['status'] in ('queued', 'running') or
                                      (job['status'] == 'completed' and time.time()-job['created'] < 900)):
                return copy.deepcopy(job)
        if any(j['status'] in ('queued', 'running') for j in jobs.values()):
            raise HTTPException(429, 'Another review is running. Wait for it to finish.')
        if len(jobs)>=20:
            oldest = min(jobs, key=lambda k: jobs[k]['created'])
            del jobs[oldest]
        job_id = uuid4().hex
        job = dict(id=job_id, url=url, created=time.time(), status='queued', stage='Queued')
        jobs[job_id] = job
        snapshot = copy.deepcopy(job)
        executor.submit(run, job_id, url)
        return snapshot


def get(job_id):
    with lock:
        if job_id not in jobs:
            raise HTTPException(404, 'Review expired or backend restarted. Start a new review.')
        return copy.deepcopy(jobs[job_id])
