"""End-to-end mart refresh test, only against an explicitly configured local database."""
import os
import uuid
from contextlib import contextmanager
from urllib.parse import urlparse, parse_qs

import psycopg2
import psycopg2.extras
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import marts, marts_admin
from services.mart_intake import review, notify

URL = os.getenv('MART_TEST_DATABASE_URL')
pytestmark = pytest.mark.skipif(not URL, reason='isolated test database not configured')


def test_customer_feedback_and_refresh(monkeypatch):
    assert urlparse(URL).hostname in ('localhost', '127.0.0.1'), 'only local test databases are allowed'
    class DB:
        @contextmanager
        def get_connection(self):
            conn = psycopg2.connect(URL, cursor_factory=psycopg2.extras.RealDictCursor)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
    monkeypatch.setattr(review, '_db', lambda: DB())
    monkeypatch.setattr(marts, '_limited', lambda *args: False)
    monkeypatch.setenv('MARTS_ADMIN_KEY', 'local-test-key-12345678901234567890')
    sent = []
    monkeypatch.setattr(notify, 'send_refresh', lambda data, link: sent.append((data, link)) or True)
    sub, mid = str(uuid.uuid4()), str(uuid.uuid4())
    with DB().get_connection() as c:
        cur = c.cursor()
        cur.execute("INSERT INTO mart_submissions (id,email,brief) VALUES (%s,%s,%s)", (sub,'test@example.com','Local test'))
        cur.execute("INSERT INTO marts (id,submission_id,email,name,lines) VALUES (%s,%s,%s,%s,%s)", (mid,sub,'test@example.com','Local test',psycopg2.extras.Json([{'label':'Local test'}])))
    app = FastAPI()
    app.include_router(marts_admin.router)
    app.include_router(marts.router)
    client = TestClient(app)
    admin = {'X-Admin-Key':'local-test-key-12345678901234567890'}
    path = f'/marts/admin/api/marts/{mid}'
    try:
        first = client.post(path+'/items', headers=admin, json={'title':'First', 'url':'https://example.com/first'}).json()['data']['id']
        assert client.patch(f'/marts/admin/api/items/{first}', headers=admin, json={'status':'approved'}).status_code == 200
        initial = client.post(path+'/publish', headers=admin, json={'send_email':False}).json()['data']['link']
        token = parse_qs(urlparse(initial).fragment)['t'][0]
        customer = {'X-Mart-Token':token}
        assert client.get(f'/marts/{mid}', headers={'X-Mart-Token':'wrong'}).status_code == 404
        event_path = f'/marts/{mid}/engagement'
        assert client.post(event_path, headers={'X-Mart-Token':'wrong'}, json={'event_type':'view'}).status_code == 404
        assert client.post(event_path, headers=customer, json={'event_type':'click'}).status_code == 422
        assert client.post(event_path, headers=customer, json={'event_type':'click','item_id':str(uuid.uuid4())}).status_code == 404
        assert client.post(event_path, headers=customer, json={'event_type':'view'}).status_code == 200
        assert client.post(event_path, headers=customer, json={'event_type':'view','is_internal':True}).status_code == 200
        assert client.post(event_path, headers=customer, json={'event_type':'click','item_id':first}).status_code == 200
        assert client.post(event_path, headers=customer, json={'event_type':'click','item_id':first,'is_internal':True}).status_code == 200
        assert client.post(f'/marts/{mid}/feedback', headers=customer, json={'message':'More linen please'}).status_code == 200
        assert client.put(f'/marts/{mid}/updates', headers=customer, json={'enabled':True}).status_code == 200
        queue = client.get('/marts/admin/api/queue?status=delivered', headers=admin).json()['data']['submissions']
        entry = next(m for subrow in queue for m in subrow['marts'] if m['id'] == mid)
        assert entry['updates_enabled'] and entry['feedback'][0]['message'] == 'More linen please'
        events = entry['engagement']
        assert {(e['event_type'], e['is_internal'], e['count']) for e in events} == {('view', False, 1), ('view', True, 1), ('click', False, 1), ('click', True, 1)}
        click = next(e for e in events if e['event_type'] == 'click' and not e['is_internal'])
        assert click['item_id'] == first and click['first_at'] and click['last_at']
        second = client.post(path+'/items', headers=admin, json={'title':'Second', 'url':'https://example.com/second'}).json()['data']['id']
        assert client.patch(f'/marts/admin/api/items/{second}', headers=admin, json={'status':'approved'}).status_code == 200
        assert [x['title'] for x in client.get(f'/marts/{mid}', headers=customer).json()['data']['items']] == ['First']
        assert client.patch(f'/marts/admin/api/items/{first}', headers=admin, json={'status':'candidate'}).status_code == 409
        monkeypatch.setattr(notify, 'send_refresh', lambda data, link: False)
        assert client.post(path+'/refresh', headers=admin).status_code == 502
        assert [x['title'] for x in client.get(f'/marts/{mid}', headers=customer).json()['data']['items']] == ['First']
        monkeypatch.setattr(notify, 'send_refresh', lambda data, link: sent.append((data, link)) or True)
        assert client.post(path+'/refresh', headers=admin).status_code == 200
        newtoken = parse_qs(urlparse(sent[0][1]).fragment)['t'][0]
        for t in (token, newtoken):
            assert [x['title'] for x in client.get(f'/marts/{mid}', headers={'X-Mart-Token':t}).json()['data']['items']] == ['Second','First']
        assert client.put(f'/marts/{mid}/updates', headers=customer, json={'enabled':False}).status_code == 200
        assert client.post(path+'/refresh', headers=admin).status_code == 409
        assert len(sent) == 1
    finally:
        with DB().get_connection() as c:
            c.cursor().execute('DELETE FROM mart_submissions WHERE id = %s', (sub,))
