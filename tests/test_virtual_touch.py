import unittest
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch

from psyche import virtual_touch as touch
from psyche.subject_input import SubjectInput


class VirtualTouchTests(unittest.TestCase):
    def test_resident_needs_a_real_offer_and_reading_receipt_and_can_replay_selected_contact(self):
        from psyche.study_activities import propose_activities, perform_activity
        from tools.blackbox_cognition import Subject
        from tools.conversation_kernel_host import initialize_resident

        with TemporaryDirectory() as folder:
            root = Path(folder)
            station = root / 'workspace/virtual-touch/station.json'
            station.parent.mkdir(parents=True)
            with closing(Subject(root)) as subject:
                k, session = subject.k, subject.session
                initialize_resident(k,session)
                k.reasoning.enable(session)
                drives=SimpleNamespace(eros_curiosity=.6,thanatos_nirvana=.1)
                now=time.time()
                def options(at):
                    return propose_activities(k,session,k.state(session),at,drives,.6)
                def contacts(at):
                    return [r for r in options(at) if r['kind']=='study_virtual_touch']
                def install(target):
                    station.write_text(json.dumps(dict(session=target,station=touch.STATION,offer_id='real-desk')),'utf8')
                install(session)
                self.assertFalse(contacts(now))
                book=next(r for r in options(now) if r.get('card_id')==touch.READING_CARD)
                reading=perform_activity(k,session,dict(book,action_id='read'),now)
                self.assertFalse(contacts(now))
                k.reasoning.step()
                install('other')
                self.assertFalse(contacts(now+1))
                install(session)
                offers=contacts(now+1)
                self.assertEqual(len(offers),12)
                self.assertEqual({r['learning_key'] for r in offers},{'virtual_touch:contact'})
                self.assertNotIn('virtual_touch:raised',json.dumps(offers))
                self.assertNotIn('virtual_touch:flat',json.dumps(offers))
                selected=dict(offers[0],action_id='decided-to-touch')
                result=perform_activity(k,session,selected,now+1)
                self.assertEqual(result['effect'],'observed')
                self.assertEqual(result['source_id'],selected['action_id'])
                self.assertEqual(result['contact_reading']['site'],selected['targets'][1])
                self.assertEqual(selected['source_id'],reading['source_id'])
                self.assertEqual(len(contacts(now+2)),11)
                self.assertIsNone(perform_activity(k,session,dict(selected, action_id='stale'),now+2))
                station.unlink()
                self.assertFalse(contacts(now+2))
                self.assertIsNone(perform_activity(k,session,dict(offers[1],action_id='after-withdrawal'),now+2))
            with closing(Subject(root)) as resumed:
                self.assertEqual(perform_activity(resumed.k,resumed.session,selected,time.time()),result)

    def test_only_the_selected_site_reveals_a_value(self):
        book = {}
        initial = list(touch.available(book))
        self.assertEqual(len(initial), 12)
        self.assertEqual(book, {})
        tile, point, site = initial[0]
        with patch.dict(touch._RELIEF, {tile: (False,)*6}):
            self.assertEqual(list(touch.available(book)), initial)
            sensed = touch.sample(book, tile, point, 'my-action', 'reading', 'offer')
        measured = sensed['operation_trace']['result']
        self.assertEqual(measured['level'], 'virtual_touch:flat')
        self.assertEqual((measured['row'], measured['column']), (1,1))
        packet = SubjectInput.model_validate(touch.observation(measured))
        self.assertEqual(packet.relations[0].roles['site'], site)
        self.assertEqual(list(touch.available(book)), initial[1:])
        self.assertIsNone(touch.sample(book,tile,point,'stale','reading','offer'))
        self.assertEqual(book['virtual_touch_observations'][site]['source'], 'my-action')

    def test_finite_station_cannot_manufacture_more_novelty(self):
        book = {}
        tile = touch.TILES[0]
        for point in (True, 0, 7, 1.5):
            self.assertIsNone(touch.sample(book,tile,point,'action','reading','offer'))
        self.assertEqual(book,{})
        for tile, point, site in list(touch.available(book)):
            event = touch.sample(book,tile,point,site,'reading','offer')
            self.assertEqual(event['source'], site)
        self.assertFalse(list(touch.available(book)))
