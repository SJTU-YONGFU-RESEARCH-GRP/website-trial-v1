"""Verify journal recovery after the server accepts a request but its reply is lost."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import m02_submit_library_coordinates as campaign


class CoordinateRecovery(unittest.TestCase):
    def test_preflight_rejects_incorrect_fixed_vector_before_request(self):
        points = [dict(coordinate=c, variables=campaign.coordinate_variables(c)) for c in campaign.COORDINATES]
        points[0]['variables']['pin_access_count'] = 2
        with patch.object(campaign, 'platform_request') as request:
            with self.assertRaisesRegex(ValueError, 'fixed coordinate h7-v095'):
                campaign.check_coordinate_readiness('http://localhost', 'ibex', points, 'config')
            request.assert_not_called()

    def test_resume_uses_bound_receipts_for_saved_coordinates(self):
        recipe, catalog = 'a'*64, 'b'*64
        config = hashlib.sha256((recipe+'/'+catalog).encode()).hexdigest()
        group = 'ibex'
        coordinates = campaign.COORDINATES
        points = [dict(coordinate=c, variables=dict(cell_height_tracks=int(c[1]),
                  vth0Scale=int(c[-3:])/100, pin_access_count=1, pin_offset_phase=0,
                  tx_arrangement='fold')) for c in coordinates]
        accepted = {}
        posts = []
        drop = True
        def request(platform, endpoint, payload=None, catalog_hash=None):
            nonlocal drop
            if endpoint == 'research-library-options':
                return dict(available=True, configurationId=config, recipe=dict(sha256=recipe),
                            catalog=dict(sha256=catalog), groups=[dict(id=group,coordinates=coordinates,points=points)])
            if endpoint == 'research-library-preflight':
                return dict(configurationId=config, groupId=group, points=[dict(p, ready=True, issues=[]) for p in points])
            if payload is None:
                return accepted[endpoint.split('/')[-1]]
            coordinate = payload['coordinate']
            posts.append(coordinate)
            key = hashlib.sha256(chr(0).join((group,coordinate,recipe,catalog)).encode()).hexdigest()[:56]
            variables = next(p['variables'] for p in points if p['coordinate']==coordinate)
            accepted.setdefault(coordinate, dict(id=coordinate, groupId=group, coordinate=coordinate,
                                variables=variables,status='queued',submissionKey='acg-lib-'+key,
                                manifestSha256=catalog,manifest=dict(sha256=catalog)))
            if drop and coordinate == coordinates[1]:
                drop = False
                raise TimeoutError
            return accepted[coordinate]

        with TemporaryDirectory() as folder, patch.object(campaign, 'platform_request', request):
            journal = Path(folder)/'journal.json'
            def submit():
                return campaign.submit('http://localhost', group, journal)
            with self.assertRaises(TimeoutError):
                submit()
            self.assertEqual(list(json.loads(journal.read_text())['preparations']), list(coordinates[:1]))
            posts.clear()
            submit()
            self.assertEqual(posts,list(coordinates[1:]))
            posts.clear()
            accepted[coordinates[0]]['status']='blocked'
            self.assertEqual(submit()['preparations'][coordinates[0]]['status'],'blocked')
            self.assertEqual(posts,[])
            accepted[coordinates[-1]]['manifestSha256']='c'*64
            with self.assertRaisesRegex(ValueError,'manifest changed'):
                submit()
            self.assertEqual(posts,[])
            accepted[coordinates[-1]]['manifestSha256']=catalog
            accepted[coordinates[-1]]['submissionKey']=accepted[coordinates[0]]['submissionKey']
            with self.assertRaisesRegex(ValueError,'identity or manifest changed'):
                submit()
            self.assertEqual(posts,[])
            for row in accepted.values():
                del row['submissionKey'], row['manifestSha256']
            self.assertEqual(set(submit()['preparations']), set(coordinates))
            self.assertEqual(posts, list(coordinates))

if __name__ == '__main__':
    unittest.main()
