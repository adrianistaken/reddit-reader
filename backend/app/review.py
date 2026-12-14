"""Full-thread, token-bounded research. No comment text is treated as instructions."""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import praw.models
import tiktoken
from fastapi import HTTPException

from .reddit_recap import KNOWN_BOTS, init_reddit_client, is_reddit_thread_url

instructions = Path(__file__).with_name('reviewer.md').read_text(encoding='utf8')
MODEL = 'gpt-6.1-terra'


def collect(url, progress=lambda **kw: None):
    reddit = init_reddit_client()
    try:
        post = reddit.submission(url=url)
        post.comment_sort = 'old'
        post.comment_limit = 500
        progress(stage='Expanding all available Reddit replies (Reddit may rate limit this)')
        remaining = post.comments.replace_more(limit=None)
        loaded = {c.id: c for c in post.comments.list() if not isinstance(c, praw.models.MoreComments)}
        authors, rows, links = {}, [], {}
        bots = {b.lower() for b in KNOWN_BOTS}
        for c in sorted(loaded.values(), key=lambda c: (c.created_utc, c.id)):
            body = c.body.strip()
            if not body or body in ('[deleted]', '[removed]') or str(c.author).lower() in bots:
                continue
            author = authors.setdefault(str(c.author), len(authors) + 1) if c.author is not None else None
            stamp = datetime.fromtimestamp(c.created_utc, timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
            rows.append([c.id, c.parent_id, stamp, author, c.score, body])
            links[c.id] = f'https://www.reddit.com/comments/{post.id}/_/{c.id}/'
        return dict(title=post.title, total=post.num_comments, retrieved=len(loaded),
                    excluded=len(loaded)-len(rows), rows=rows,
                    partial=bool(remaining) or len(loaded) < post.num_comments,
                    clipped=False), links
    finally:
        if hasattr(reddit, "close"):
            reddit.close()


def chunks(rows, budget=24000):
    """Consecutive windows with parent context and a short reaction overlap; no sampling."""
    enc = tiktoken.get_encoding('o200k_base')
    by_id = {r[0]: r for r in rows}
    batches, batch, size = [], [], 0
    for row in rows:
        cost = len(enc.encode(json.dumps(row, ensure_ascii=False), disallowed_special=()))
        if cost > budget:
            raise HTTPException(400, 'A comment exceeds the review context budget. Nothing was silently shortened.')
        if batch and size + cost > budget:
            batches.append(batch)
            batch, size = [], 0
        batch.append(row)
        size += cost
    if batch:
        batches.append(batch)
    for i, batch in enumerate(batches):
        ids = {r[0] for r in batch}
        context = {r[0]: r for r in (batches[i-1][-10:] if i else []) if r[0] not in ids}
        for r in batch:
            parent = by_id.get(r[1].removeprefix('t1_'))
            if parent and parent[0] not in ids:
                context[parent[0]] = parent
        # Parent context is additive. Split the main windows conservatively to leave room.
        yield dict(rows=batch, context=list(context.values()))


def stream_events(lines):
    """Parse SSE records, including comments, multi-line data and a final unclosed record."""
    data = []
    for line in lines:
        if not line:
            if data:
                raw = '\n'.join(data)
                if raw != '[DONE]':
                    yield json.loads(raw)
                data = []
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
    if data and '\n'.join(data) != '[DONE]':
        yield json.loads('\n'.join(data))


def request_notes(data, model, key, on_text=lambda text: None):
    payload = dict(model=model, store=False, stream=True, max_output_tokens=16000,
                   instructions=instructions, input=json.dumps(data, ensure_ascii=False))
    if model.startswith(('gpt-5', 'gpt-6')):
        payload['reasoning'] = {'effort': 'low'}
    enc = tiktoken.get_encoding('o200k_base')
    # Conservative ceiling includes context and instructions, leaving output headroom.
    if len(enc.encode(payload['input'] + instructions, disallowed_special=())) > 100000:
        raise HTTPException(400, 'Review window exceeds 100,000 input tokens including parent context. No comments were silently discarded.')
    # Retry only explicit HTTP failures before a response stream begins.
    # A broken stream may already be billed and must not restart automatically.
    for attempt in range(3):
        try:
            with httpx.stream('POST', 'https://api.openai.com/v1/responses',
                              headers={'Authorization': 'Bearer ' + key},
                              json=payload, timeout=httpx.Timeout(240, connect=15)) as response:
                if response.status_code in (429, 500, 502, 503) and attempt < 2:
                    try:
                        delay = min(30, max(1, float(response.headers.get('retry-after', 2 ** (attempt + 1)))))
                    except ValueError:
                        delay = 2 ** (attempt + 1)
                else:
                    if response.status_code == 429:
                        raise HTTPException(429, 'OpenAI rate limit or billing quota reached. Check API billing and limits.')
                    if response.status_code in (401, 403):
                        raise HTTPException(502, 'OpenAI rejected the backend key or model access. Check your API project.')
                    if response.is_error:
                        raise HTTPException(502, 'OpenAI rejected the request. Check model access and context settings.')
                    text, result = '', None
                    for event in stream_events(response.iter_lines()):
                        kind = event.get('type')
                        if kind == 'response.output_text.delta':
                            text += event['delta']
                            on_text(text)
                        elif kind in ('response.completed', 'response.incomplete'):
                            result = event['response']
                            break
                        elif kind in ('error', 'response.failed'):
                            raise HTTPException(502, 'OpenAI stopped the response. Any notes received so far are preserved.')
                    if result is None:
                        raise HTTPException(502, 'OpenAI stream ended unexpectedly. Any notes received so far are preserved; no automatic retry was made.')
                    notes = '\n'.join(p['text'] for item in result.get('output', []) if item['type'] == 'message'
                                      for p in item['content'] if p['type'] == 'output_text').strip() or text.strip()
                    if not notes:
                        raise HTTPException(502, 'OpenAI returned no usable research notes.')
                    on_text(notes)
                    return notes, result.get('usage', {}), result.get('status') != 'completed'
            time.sleep(delay)
        except httpx.TimeoutException as exc:
            raise HTTPException(504, 'OpenAI timed out. Any notes received are preserved; no automatic retry was made to avoid duplicate charges.') from exc
        except httpx.HTTPError as exc:
            raise HTTPException(502, 'OpenAI connection interrupted. Any notes received are preserved; no automatic retry was made.') from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(502, 'OpenAI returned an invalid response stream. Any notes received are preserved.') from exc


def review_thread(url, progress=lambda **kw: None):
    if not is_reddit_thread_url(url):
        raise HTTPException(400, 'Enter a Reddit thread URL.')
    key = os.getenv('OPENAI_API_KEY', '').strip()
    if not key:
        raise HTTPException(503, 'Set OPENAI_API_KEY in the backend .env to enable reviews.')
    try:
        data, links = collect(url, progress)
    except (Exception, SystemExit) as exc:
        raise HTTPException(502, 'Could not load Reddit comments. Check the URL and Reddit credentials; Reddit may be unavailable or rate limited.') from exc
    rows = data.pop('rows')
    if not rows:
        raise HTTPException(400, 'No readable comments found.')
    model = os.getenv('OPENAI_MODEL') or MODEL
    batches = list(chunks(rows))
    output, usage, incomplete, analyzed = [], {'input_tokens': 0, 'output_tokens': 0}, False, 0
    for i, batch in enumerate(batches):
        progress(stage=f'Analyzing chronological window {i+1} of {len(batches)}', retrieved=data['retrieved'],
                 phase='analyzing', generated_chars=0, eligible=len(rows), analyzed=analyzed, windows=len(batches), completed_windows=i)
        heading = (f'## Research window {i+1} · {batch["rows"][0][2]} to {batch["rows"][-1][2]} UTC\n\n' if len(batches)>1 else '')
        live_text, last_update = '', 0

        def publish_text(text):
            nonlocal live_text, last_update
            live_text = text
            now = time.monotonic()
            if now - last_update >= .5:
                progress(phase='writing', generated_chars=len(text),
                         stage=f'Writing research notes · window {i+1} of {len(batches)}',
                         partial_result=dict(**data, count=analyzed, eligible=len(rows),
                                             notes='\n\n'.join(output + [heading + text]), links=links,
                                             incomplete=True, model=model, usage=usage.copy()))
                last_update = now

        try:
            notes, tokens, cut = request_notes(dict(title=data['title'], window=i+1, windows=len(batches),
                                                    columns=['id', 'parent', 'UTC', 'author', 'score', 'body'], **batch), model, key, on_text=publish_text)
        except HTTPException as exc:
            if live_text:
                output.append(heading + live_text)
            if not output:
                raise
            output.append(f'## Review interrupted\n\n{exc.detail} Remaining windows were not analyzed.')
            incomplete = True
            break
        output.append(heading + notes)
        for name in usage:
            usage[name] += tokens.get(name, 0)
        incomplete |= cut
        analyzed += len(batch['rows'])
        # Preserve already-paid results even if a later window fails.
        progress(analyzed=analyzed, completed_windows=i+1, generated_chars=0, partial_result=dict(**data, count=analyzed, eligible=len(rows), notes='\n\n'.join(output),
                                     links=links, incomplete=True, model=model, usage=usage.copy()))
    rates = {'gpt-6.1-terra': (1, 5), 'gpt-5.4-mini': (.75, 4.5)}
    price = rates.get(model)
    cost = (usage['input_tokens']*price[0]+usage['output_tokens']*price[1])/1e6 if price else None
    return dict(**data, count=analyzed, eligible=len(rows), notes='\n\n'.join(output), links=links,
                incomplete=incomplete, model=model, usage=usage, estimated_cost_usd=cost, windows=len(batches))
