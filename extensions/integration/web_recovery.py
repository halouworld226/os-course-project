"""Opt-in bridge reconciliation; C++ image state remains authoritative."""
import json
from urllib.parse import urlsplit


def with_recovery(base_class):
    class RecoveryWebApp(base_class):
        def refresh_known(self, username, ticket=None):
            with self.lock:
                records = [dict(job) for key, job in self.jobs.items()
                           if job.get('job_id') and (ticket is None or key == ticket)
                           and (username == 'admin' or job['owner'] == username)]
            present = None
            for record in records:
                job_id = record['job_id']
                try:
                    status = json.loads(self.send('STATUS ' + job_id, username=record['owner']))
                    update = {'state': status['state'], 'status': status}
                    missing = False
                except ValueError as error:
                    if str(error).startswith('server is busy;'):
                        raise
                    if present is None:
                        # ACTIVE first, LIST second covers the live->complete
                        # transition. These are internal admin reads; only the
                        # already-authorized local record is returned below.
                        active = json.loads(self.send('ACTIVE'))['jobs']
                        completed = json.loads(self.send('LIST'))['jobs']
                        present = {job['job_id'] for job in active + completed}
                    if job_id in present:
                        raise
                    if record["state"] == "cancelled":
                        continue  # Successful cancellation removed the inode subtree.
                    missing = True
                    update = {'state': 'unavailable', 'error': 'This job is not available in the current disk image'}
                with self.lock:
                    current = self.jobs.get(record['ticket'])
                    if not current or current.get('job_id') != job_id:
                        continue
                    if current['state'] == 'cancelled' and record['state'] != 'cancelled':
                        continue  # A cancel completed while STATUS was in flight.
                    current.update(update)
                    if missing:
                        current.pop('status', None)
                    else:
                        current.pop('error', None)
                    self.save()

        def sync_completed(self, username):
            super().sync_completed(username)
            self.refresh_known(username)

        def dispatch(self, method, target, headers, body):
            path = urlsplit(target).path
            username = self.authenticated(headers)
            if method == 'GET' and path == '/api/extensions':
                if not username:
                    return self.response(401, {'error': 'Sign in to continue'})
                if username != 'admin':
                    return self.response(403, {'error': 'Administrator access required'})
                try:
                    return self.response(200, json.loads(self.send('EXTENSIONS')))
                except (OSError, ValueError) as error:
                    return self.response(502, {'error': str(error)})
            if method == 'GET' and username and path.startswith('/api/jobs/'):
                # Refresh a bound ticket before displaying or exporting it.
                # Do not repeat submissions or create a new job on reconnect.
                try:
                    self.refresh_known(username, path.split('/')[3])
                except (OSError, ValueError) as error:
                    return self.response(502, {'error': str(error)})
            return super().dispatch(method, target, headers, body)

    return RecoveryWebApp
