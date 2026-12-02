from json import loads
import os
from pathlib import Path
import subprocess
import sys

from typecase.loan_ticket.service import stored
from typecase.desk import Desk, principal
from typecase.domain import ROUTE, replay
from typecase.http_api import dispatch
from typecase.primitives import Problem
from tests import Workspace


def paged_matrix(key, drawer, height, **extra):
    row = {'audience':['reader','reviewer'],
           'body':'宋体宝字异体，字面为镜刻。用排架北侧抽屉量规复测，铅脚保留旧库标。',
           'closes':1796205600,
           'fields':{'drawer':drawer,'edition_year':1952,'face':'寶','height_mm':height,
                     'orientation':'mirrored','series':'song'},
           'group':'north','key':key,'label':'小楷反向','market':'letterpress',
           'opens':1796173200,'revision':1,'tags':['宝','异体']}
    row.update(extra)
    return row


class TestReceipt(Workspace):
    def test_empty_result_has_zero_coverage_and_a_named_outcome(self):
        # TRAP-43: an empty positive set has a deliberate zero-coverage state.
        self.install_catalog()
        empty=self.desk.lookup({**self.case['normal'],'query':'-不可用','request':'empty-evidence'},self.reader)
        self.assertEqual(empty['status'],'insufficient_evidence')
        self.assertEqual(empty['rows'],[])
        self.assertEqual(empty['metrics']['query_coverage'],0)

    def test_mixed_batch_matches_single_request(self):
        # TRAP-53: a neighboring query of a different length cannot bias this one.
        self.install_catalog()
        self.install_observations()
        normal=self.case['normal']
        one=self.desk.lookup(normal,self.reader)
        mixed=self.desk.lookup_many({'queries':[{**normal,'query':'unexpectedword '*12,'request':'not-in-domain'},normal]},self.reader)
        self.assertEqual(mixed['decisions'][1],one)
        self.assertEqual(mixed['decisions'][0]['rows'],[])

    def test_revision_invalidates_every_stage_and_returns_from_new_process(self):
        # TRAP-54: an index built under the old dictionary cannot leak through a publish.
        self.install_catalog()
        self.install_observations()
        first=self.desk.lookup(self.case['normal'],self.reader)
        self.desk.stage(self.case['delta'])
        self.desk.release({'expected':1,'batch':self.case['delta']['batch'],'aliases':self.case['aliases_next']})
        fresh=Desk(self.path).lookup(self.case['normal'],self.reader)
        self.assertNotEqual(first['settings_stamp'],fresh['settings_stamp'])
        self.assertEqual(fresh['versions'],dict(terms=2,index=2,policy=2,receipt=2))
        self.assertIn('复核',fresh['query']['effective'])

    def test_followup_and_retry_reauthorize_revoked_listing(self):
        self.install_catalog()
        self.install_observations()
        question=self.case['normal']
        first=self.desk.lookup(question,self.reader)
        target=first['rows'][0]['key']
        self.desk.update({'event':'access-narrowed','kind':'access','target':target,'revision':1,
                          'at':self.at,'data':{'roles':['reviewer']}})
        retry=self.desk.lookup(question,self.reader)
        follow=self.desk.lookup({**question,'request':'second-look','query':'还有呢','follows':question['request']},self.reader)
        self.assertNotIn(target,{row['key'] for row in retry['rows']})
        self.assertNotIn(target,{row['key'] for row in follow['rows']})
        self.assertTrue(follow['query']['follows_context'])
        other=principal('reader','another-reader')
        with self.assertRaisesRegex(Problem,'UNKNOWN_PREVIOUS_REQUEST'):
            self.desk.lookup({**question,'request':'private','follows':question['request']},other)

    def test_followup_pages_skip_served_and_absorb_new_arrivals(self):
        # TRAP-61: a continued loan ticket never re-lists served matrices, and a
        # newly shelved compliant matrix enters the next page at its live rank.
        rows=[paged_matrix('m-one','N-01',23.31),paged_matrix('m-two','N-02',23.32),
              paged_matrix('m-three','N-03',23.33),paged_matrix('m-low','N-09',23.35)]
        self.desk.stage({'batch':'paged-feed','rows':rows})
        self.desk.release({'batch':'paged-feed','expected':0,'aliases':self.case['aliases'],'at':self.at})
        ask={**self.case['normal'],'limit':2}
        first=self.desk.lookup({**ask,'request':'page-1'},self.reader)
        self.assertEqual([row['key'] for row in first['rows']],['m-one','m-two'])
        independent=self.desk.lookup({**ask,'request':'other-slip'},self.reader)
        self.assertEqual([row['key'] for row in independent['rows']],['m-one','m-two'])
        self.desk.stage({'batch':'paged-delta','rows':[paged_matrix('m-new','N-00',23.31)]})
        self.desk.release({'batch':'paged-delta','expected':1,'at':self.at})
        second=self.desk.lookup({**ask,'request':'page-2','query':'还有呢','follows':'page-1'},self.reader)
        self.assertEqual([row['key'] for row in second['rows']],['m-new','m-three'])
        self.assertTrue(second['query']['follows_context'])
        self.assertEqual(second['versions']['index'],2)
        self.assertEqual(second['metrics']['considered'],3)
        retry=self.desk.lookup({**ask,'request':'page-2','query':'还有呢','follows':'page-1'},self.reader)
        self.assertEqual(retry['rows'],second['rows'])
        third=self.desk.lookup({**ask,'request':'page-3','query':'还有呢','follows':'page-2'},self.reader)
        self.assertEqual([row['key'] for row in third['rows']],['m-low'])

    def test_followup_rejudges_reserved_withdrawn_and_returned_matrices(self):
        # TRAP-62: a follow-up re-evaluates the live desk: reserved or withdrawn
        # matrices leave recall at once, and an early-returned matrix re-enters.
        rows=[paged_matrix('m-one','N-01',23.31),paged_matrix('m-two','N-02',23.32),
              paged_matrix('m-three','N-03',23.33),paged_matrix('m-four','N-04',23.34),
              paged_matrix('m-five','N-05',23.35),paged_matrix('m-six','N-06',23.36)]
        self.desk.stage({'batch':'rejudged-feed','rows':rows})
        self.desk.release({'batch':'rejudged-feed','expected':0,'aliases':self.case['aliases'],'at':self.at})
        ask={**self.case['normal'],'limit':2}
        first=self.desk.lookup({**ask,'request':'slip-1'},self.reader)
        self.assertEqual([row['key'] for row in first['rows']],['m-one','m-two'])
        self.desk.update({'event':'hold-3','kind':'reservation','target':'m-three','revision':1,
                          'at':self.at,'data':{'request':'hold-3','opens':self.at,'closes':self.at+900}})
        second=self.desk.lookup({**ask,'request':'slip-2','query':'还有呢','follows':'slip-1'},self.reader)
        self.assertEqual([row['key'] for row in second['rows']],['m-four','m-five'])
        self.assertEqual(second['filters'],{'DRAWER_RESERVED':1})
        self.assertEqual(second['metrics']['considered'],4)
        self.desk.update({'event':'hold-3-short','kind':'reservation','target':'m-three','revision':1,
                          'at':self.at+30,'data':{'request':'hold-3','opens':self.at,'closes':self.at+60}})
        self.desk.stage({'batch':'rejudged-delta','rows':[{'key':'m-six','revision':2,'withdraw':True}]})
        self.desk.release({'batch':'rejudged-delta','expected':1,'at':self.at+90})
        later={**ask,'at':self.at+120,'facts':{**ask['facts'],'opens':self.at+120}}
        third=self.desk.lookup({**later,'request':'slip-3','query':'还有呢','follows':'slip-2'},self.reader)
        self.assertEqual([row['key'] for row in third['rows']],['m-three'])
        self.assertEqual(third['metrics']['indexed'],1)
        self.assertEqual(third['versions']['index'],2)

    def test_request_id_collision_does_not_overwrite_saved_context(self):
        self.install_catalog()
        self.install_observations()
        original=self.case['normal']
        self.desk.lookup(original,self.reader)
        with self.assertRaisesRegex(Problem,'REQUEST_ID_CONFLICT'):
            self.desk.lookup({**original,'query':'another-word'},self.reader)
        with self.desk.store.transaction() as connection:
            data=stored(connection,':'.join((self.reader.market,self.reader.role,self.reader.name)),original['request'])
        self.assertEqual(data['question'],original['query'])

    def test_end_to_end_replay_reconciles_every_stage(self):
        actual=replay(self.desk)
        self.assertEqual(actual['health']['storage'],'wal')
        self.assertEqual(len(actual['initial_import']['quarantine']),4)
        for name, edition in (('normal',1),('degraded',1),('updated',2),('restored',3)):
            result=actual[name]
            self.assertEqual(set(result['versions'].values()),{edition})
            portions=result['metrics']
            self.assertEqual(portions['considered'],portions['eligible']+portions['withheld'])
        self.assertEqual(actual['rollback']['suppressed'],['archived-proof'])
        self.assertEqual(actual['normal']['rows'][0]['reason'],self.case['expect']['baseline'])

    def test_http_dispatch_permissions_and_normal_result(self):
        status,health=dispatch(self.desk,'GET','/healthz')
        self.assertEqual((status,health['edition']),(200,0))
        with self.assertRaisesRegex(Problem,'OPERATOR_TOKEN_REQUIRED'):
            dispatch(self.desk,'POST','/api/import',self.case['feed'])
        self.install_catalog()
        self.install_observations()
        status,answer=dispatch(self.desk,'POST',ROUTE,self.case['normal'])
        self.assertEqual(status,200)
        self.assertEqual(answer['rows'][0]['reason'],self.case['expect']['baseline'])

    def test_cli_replay_is_structured_and_uses_separate_state(self):
        completed=subprocess.run([sys.executable,'-m','typecase','demo'],cwd=Path(__file__).resolve().parents[1],
                                 env={**os.environ,'PYTHONPATH':'src','PYTHONDONTWRITEBYTECODE':'1'},
                                 capture_output=True,check=True,text=True)
        demo=loads(completed.stdout)
        self.assertEqual(demo['normal']['rows'][0]['reason'],self.case['expect']['baseline'])
        self.assertEqual(demo['rollback']['edition'],3)
        self.assertEqual(self.desk.inspect()['edition'],0)

    def test_invalid_batch_is_atomic(self):
        self.install_catalog()
        self.install_observations()
        item=self.case['normal']
        with self.assertRaisesRegex(Problem,'REQUEST_ID_CONFLICT'):
            self.desk.lookup_many({'queries':[item,{**item,'query':'other-query'}]},self.reader)
        owner=':'.join((self.reader.market,self.reader.role,self.reader.name))
        with self.desk.store.transaction() as conn:
            self.assertIsNone(stored(conn,owner,item['request']))

    def test_persisted_receipts_feed_the_domain_operating_report(self):
        self.install_catalog()
        self.install_observations()
        self.desk.lookup(self.case['normal'],self.reader)
        restarted = Desk(self.path)
        summary = restarted.inspect()['traffic']
        self.assertEqual(summary['recent_receipts'],1)
        self.assertEqual(summary['by_edition'],{'1':1})
        self.assertTrue(summary['drawer_loan']['drawer_offers'])
