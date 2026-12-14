import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.main import app
from app.review import collect, chunks, request_notes, review_thread, stream_events
from app.reddit_recap import is_reddit_thread_url
from app import review_jobs


class ReviewTest(unittest.TestCase):
    def test_url_boundary(self):
        self.assertTrue(is_reddit_thread_url('https://reddit.com/r/DotA2/comments/abc/title/'))
        self.assertFalse(is_reddit_thread_url('https://redd.it.evil.com/abc'))
        self.assertFalse(is_reddit_thread_url('https://reddit.com.evil.com/r/DotA2/comments/abc'))

    @patch('app.review.init_reddit_client')
    def test_collection(self, client):
        post = client.return_value.submission.return_value
        post.id, post.title, post.num_comments = 'abc', 'Final', 5
        def c(id, parent, stamp, body='x', author='person'):
            return SimpleNamespace(id=id, parent_id=parent, created_utc=stamp, body=body, author=author, score=-2)
        a = c('a', 't3_abc', 1, 'long '*1000, None)
        b = c('b', 't1_a', 2)
        post.comments.list.return_value = [b, a, a, c('c', 't3_abc', 3, '[removed]'), c('d','t3_abc',4,author='automoderator')]
        post.comments.replace_more.return_value = []
        data, links = collect('https://redd.it/abc')
        self.assertEqual([r[0] for r in data['rows']], ['a', 'b'])
        self.assertEqual(data['rows'][0][5], a.body.strip())
        self.assertEqual(data['rows'][1][1], 't1_a')
        self.assertEqual(data['retrieved'], 4)
        self.assertEqual(data['excluded'], 2)
        self.assertTrue(data['partial'])
        self.assertIn('/abc/_/b/', links['b'])
        post.comments.replace_more.assert_called_once_with(limit=None)
        client.return_value.close.assert_called_once()

    def test_chunk_coverage_and_parent(self):
        rows = [[str(i), 't1_0' if i else 't3_post', 'UTC', 1, 0, 'reaction '*100] for i in range(30)]
        batches = list(chunks(rows, budget=1000))
        self.assertGreater(len(batches), 1)
        self.assertEqual([r for b in batches for r in b['rows']], rows)
        self.assertIn(rows[0], batches[-1]['context'])

    @patch('app.review.httpx.stream')
    def test_api_contract(self, api):
        api.return_value = http_stream({'status':'completed','usage':{'input_tokens':10,'output_tokens':20},
             'output':[{'type':'message','content':[{'type':'output_text','text':'Watch [a]'}]}]})
        updates = []
        notes, usage, incomplete = request_notes({'rows':[]}, 'gpt-6.1-terra', 'secret', updates.append)
        self.assertEqual(updates[0], 'Watch ')
        self.assertEqual(updates[-1], 'Watch [a]')
        self.assertFalse(incomplete)
        payload = api.call_args.kwargs['json']
        self.assertFalse(payload['store'])
        self.assertTrue(payload['stream'])
        self.assertNotIn('tools', payload)
        self.assertEqual(usage['output_tokens'], 20)
        api.return_value = http_stream({}, 401)
        with self.assertRaises(HTTPException) as caught:
            request_notes({}, 'gpt-6.1-terra', 'secret')
        self.assertEqual(caught.exception.status_code, 502)

    @patch.dict(os.environ, OPENAI_API_KEY='test')
    @patch('app.review.request_notes')
    @patch('app.review.collect')
    def test_usage_and_partial_failure(self, collect_mock, api):
        rows = [[str(i), 't3_post', 'UTC', 1, 0, 'body'] for i in range(2)]
        collect_mock.return_value = ({'title':'Final','rows':rows,'total':2,'retrieved':2,'excluded':0,'partial':False,'clipped':False}, {})
        api.side_effect = [('Notes', {'input_tokens':100, 'output_tokens':20}, False), HTTPException(429, 'Quota')]
        with patch('app.review.chunks', return_value=iter([{'rows':[rows[0]],'context':[]},{'rows':[rows[1]],'context':[]}])):
            result = review_thread('https://redd.it/abc')
        self.assertEqual(result['count'], 1)
        self.assertTrue(result['incomplete'])
        self.assertEqual(result['usage']['input_tokens'], 100)
        self.assertIn('Quota', result['notes'])

    @patch.dict(os.environ, APP_USERNAME='user', APP_PASSWORD='pass', OPENAI_API_KEY='test')
    def test_route_auth_and_dedup(self):
        client = TestClient(app)
        payload = {'url':'https://redd.it/abc'}
        self.assertEqual(client.post('/api/review',json=payload).status_code, 401)
        with patch('app.review_jobs.executor.submit') as submit, patch.dict(review_jobs.jobs, {}, clear=True):
            a = client.post('/api/review',json=payload,auth=('user','pass'))
            b = client.post('/api/review',json=payload,auth=('user','pass'))
            self.assertEqual(a.status_code, 202)
            self.assertEqual(a.json()['id'], b.json()['id'])
            submit.assert_called_once()
            self.assertEqual(client.get('/api/review/'+a.json()['id'],auth=('user','pass')).status_code,200)
        with patch.dict(os.environ, OPENAI_API_KEY=''):
            self.assertEqual(client.post('/api/review',json=payload,auth=('user','pass')).status_code,503)

    @patch('app.review_jobs.review_thread')
    def test_worker_retains_paid_partial_results_on_failure(self, review):
        def fail(url, progress):
            progress(partial_result={'notes':'Paid notes', 'count':10})
            raise HTTPException(504, 'Timed out')
        review.side_effect = fail
        with patch.dict(review_jobs.jobs, {'job':{'status':'queued'}}, clear=True):
            review_jobs.run('job', 'https://redd.it/abc')
            job = review_jobs.get('job')
            self.assertEqual(job['status'], 'failed')
            self.assertEqual(job['partial_result']['notes'], 'Paid notes')
            self.assertEqual(job['error'], 'Timed out')

    @patch('app.review.httpx.stream')
    def test_timeout_not_retried(self, api):
        import httpx
        api.side_effect = httpx.ReadTimeout('timeout')
        with self.assertRaises(HTTPException) as caught:
            request_notes({}, 'gpt-6.1-terra', 'secret')
        self.assertEqual(caught.exception.status_code, 504)
        api.assert_called_once()

    def test_sse_multiline_and_final_record(self):
        lines = [': keepalive', 'data: {"type":', 'data: "response.created"}', '',
                 'data: {"type":"response.completed"}']
        self.assertEqual([e['type'] for e in stream_events(lines)], ['response.created', 'response.completed'])

    @patch('app.review.httpx.stream')
    def test_broken_stream_keeps_text_and_does_not_retry(self, api):
        api.return_value = http_stream({}, events=[{'type':'response.output_text.delta','delta':'Partial lead'}])
        updates = []
        with self.assertRaises(HTTPException) as caught:
            request_notes({}, 'gpt-6.1-terra', 'secret', updates.append)
        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(updates, ['Partial lead'])
        api.assert_called_once()

    @patch('app.review.httpx.stream')
    def test_incomplete_stream_has_usage(self, api):
        api.return_value = http_stream({}, events=[
            {'type':'response.output_text.delta','delta':'Short notes'},
            {'type':'response.incomplete','response':{'status':'incomplete','usage':{'output_tokens':99}}}])
        notes, usage, incomplete = request_notes({}, 'gpt-6.1-terra', 'secret')
        self.assertEqual(notes, 'Short notes')
        self.assertTrue(incomplete)
        self.assertEqual(usage['output_tokens'], 99)

    @patch.dict(os.environ, OPENAI_API_KEY='test')
    @patch('app.review.request_notes')
    @patch('app.review.collect')
    def test_live_first_window_survives_disconnect(self, collect_mock, api):
        collect_mock.return_value = ({'title':'Final','rows':[['a','t3_post','UTC',1,0,'body']],
                                      'total':1,'retrieved':1,'excluded':0,'partial':False,'clipped':False}, {'a':'https://reddit.com/'})
        def interrupted(data, model, key, on_text):
            on_text('Live draft [a]')
            raise HTTPException(502, 'Connection lost')
        api.side_effect = interrupted
        updates = []
        result = review_thread('https://redd.it/abc', lambda **kw: updates.append(kw))
        self.assertTrue(any(u.get('phase') == 'writing' for u in updates))
        self.assertIn('Live draft [a]', result['notes'])
        self.assertTrue(result['incomplete'])
        self.assertEqual(result['count'], 0)

    @patch.dict(os.environ, APP_USERNAME='user', APP_PASSWORD='pass')
    @patch('app.main.build_recap')
    def test_markdown_route(self, build):
        build.return_value = dict(title='Final',subreddit='DotA2',url='https://redd.it/abc',comment_count=2,markdown='# Recap',filename='recap.md')
        response = TestClient(app).post('/api/recap',json={'url':'https://redd.it/abc'},auth=('user','pass'))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['markdown'], '# Recap')


def http_stream(data, status=200, events=None):
    if events is None:
        events = [{'type':'response.created'},
                  {'type':'response.output_text.delta','delta':'Watch '},
                  {'type':'response.output_text.delta','delta':'[a]'},
                  {'type':'response.completed','response':data}]
    lines = [line for event in events for line in ('event: ' + event['type'], 'data: ' + json.dumps(event), '')]
    response = SimpleNamespace(status_code=status, is_error=status>=400, headers={}, iter_lines=lambda:iter(lines))
    context = Mock()
    context.__enter__ = Mock(return_value=response)
    context.__exit__ = Mock(return_value=False)
    return context
