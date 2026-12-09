"""Reject stale provenance/deployment and describe observed, varying counts."""
import unittest
from evidence_checks import check_provenance, check_configuration, window_counts, source_hashes


class EvidenceChecks(unittest.TestCase):
    def test_old_binary_and_wrong_revision_rejected(self):
        measured = {'source_head': 'new', 'server_sha256': 'new-binary', 'source_sha256': {'src': 'new'}}
        check_provenance(measured, 'new', 'new-binary', {'src': 'new'})
        for key, value in [('source_head', 'old'), ('server_sha256', 'old-binary'), ('source_sha256', {'src': 'old'})]:
            with self.assertRaises(ValueError):
                check_provenance(dict(measured, **{key: value}), 'new', 'new-binary', {'src': 'new'})

    def test_deployment_wrong_settings_rejected(self):
        good = dict(policy='aging', aging_ms=1000, recovery=True, cache={'capacity': 4096})
        check_configuration(good)
        for key, value in [('policy', 'priority'), ('aging_ms', 500), ('recovery', False), ('cache', {'capacity': 0})]:
            with self.assertRaises(ValueError):
                check_configuration(dict(good, **{key: value}))

    def test_report_describes_partial_progress(self):
        runs = [dict(scenario='backlog', policy='aging', repeat=i+1, low_dispatches_in_window=n)
                for i,n in enumerate([0, 2, 4])]
        self.assertEqual(window_counts(runs, 'aging'), '0/4、2/4、4/4')

    def test_source_manifest_includes_build_inputs(self):
        hashes = source_hashes()
        for name in ['src/server.cpp', 'extensions/scheduling/policy_queue.hpp', 'extensions/tools/build.py']:
            self.assertEqual(len(hashes[name]), 64)


if __name__ == '__main__':
    unittest.main()
