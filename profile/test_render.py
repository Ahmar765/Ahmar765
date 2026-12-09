"""Meaningful data and artifact checks. Run: python -m unittest discover -s profile -p test_*.py"""
import base64
from datetime import date, timedelta
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parent))
import render as r
from fontTools.ttLib import TTFont


class DataTests(unittest.TestCase):
    def test_streak_preserves_yesterday_until_today_has_activity(self):
        days=[{'date':'2026-11-29','count':1},{'date':'2026-11-30','count':2},{'date':'2026-12-01','count':3},{'date':'2026-12-02','count':0}]
        current,best=r.streaks(days)
        self.assertEqual(len(current),3)
        self.assertEqual(len(best),3)
        self.assertEqual(current[-1],date(2026,12,1))

    def test_streak_does_not_bridge_a_missing_day(self):
        current,best=r.streaks([{'date':'2026-12-01','count':3},{'date':'2026-12-03','count':2}])
        self.assertEqual(len(current),1)
        self.assertEqual(len(best),1)

    def test_badge_tier_and_escaped_text(self):
        p=r.AchievementParser()
        p.feed('<img alt="Achievement: Pull Shark" src="/achievements/shark.png"><span class="achievement-tier-label">x3</span><img alt="Achievement: Pair Extraordinaire" src="/achievements/pair.png">')
        self.assertEqual(p.badges,{'Pull Shark':3,'Pair Extraordinaire':1})
        c=r.Card('test','test',150)
        self.assertIn('R&amp;D &lt;team&gt;',c.text(20,40,'R&D <team>'))

    def test_graphql_paginates_repos_and_aggregates_byte_totals(self):
        def repo(name,stars,isfork=False):
            return {'name':name,'description':None,'url':'https://github.com/example/'+name,'isFork':isfork,'stargazerCount':stars,'languages':{'edges':[{'size':100,'node':{'name':'Python','color':'#3776AB'}}]}}
        first={'name':'Example','createdAt':'2020-01-01T00:00:00Z','followers':{'totalCount':2},'pullRequests':{'totalCount':3},'issues':{'totalCount':4},'repositoriesContributedTo':{'totalCount':5},'contributionsCollection':{'totalCommitContributions':7,'contributionCalendar':{'weeks':[{'contributionDays':[{'date':'2026-12-02','contributionCount':8}]}]}},'repositories':{'totalCount':3,'nodes':[repo('one',2)],'pageInfo':{'hasNextPage':True,'endCursor':'cursor-1'}}}
        second={'repositories':{'nodes':[repo('two',3),repo('fork',4,True)],'pageInfo':{'hasNextPage':False,'endCursor':None}}}
        with patch.dict(r.os.environ,{'GITHUB_TOKEN':'unit-test-never-sent'}),patch.object(r,'OFFLINE',False),patch.object(r,'graphql',side_effect=[first,second]) as api:
            d=r.fetch_data()
        self.assertEqual(api.call_count,2)
        self.assertEqual(api.call_args_list[1].args[1]['after'],'cursor-1')
        self.assertEqual(d['stars'],9)
        self.assertEqual(d['languages'][0]['bytes'],200)
        self.assertEqual(d['days'][0]['count'],8)
        self.assertEqual(d['source'],'live')

    def test_no_token_fallback_is_labelled_sample(self):
        with patch.object(r,'OFFLINE',True):
            data=r.fetch_data()
        self.assertEqual(data['source'],'sample')
        self.assertEqual(len(data['days']),365)

    def test_public_rest_fallback_fetches_followers_and_stars_without_token(self):
        user={'followers':5,'public_repos':18,'created_at':'2023-08-27T12:49:33Z'}
        repos=[{'name':'Reporting-System','fork':False,'stargazers_count':3,'description':'Desc','pushed_at':'2026-12-09T00:00:00Z','language':'TypeScript','languages_url':'https://api.github.com/repos/u/Reporting-System/languages'}]
        langs={'TypeScript':400,'Python':100}
        cal='<table><td data-date="2026-12-08" data-level="1" id="c1"></td><tool-tip for="c1">4 contributions on December 8.</tool-tip></table>'
        def fake_req(url,payload=None):
            if url.endswith('/users/'+r.USER): return json.dumps(user).encode()
            if '/repos?' in url and 'page=1' in url: return json.dumps(repos).encode()
            if '/repos?' in url: return b'[]'
            if url.endswith('/languages'): return json.dumps(langs).encode()
            if url.endswith('/contributions'): return cal.encode()
            if 'type:pr' in url: return json.dumps({'total_count':2}).encode()
            if 'type:issue' in url: return json.dumps({'total_count':1}).encode()
            raise AssertionError(url)
        with patch.object(r,'OFFLINE',False),patch.object(r,'github_token',return_value=None),patch.object(r,'request',side_effect=fake_req):
            d=r.fetch_data()
        self.assertEqual(d['source'],'live')
        self.assertEqual(d['followers'],5)
        self.assertEqual(d['stars'],3)
        self.assertEqual(d['repos'],18)
        self.assertEqual(d['prs'],2)
        self.assertEqual(d['issues'],1)
        self.assertEqual(d['commits'],4)
        self.assertEqual(d['languages'][0]['name'],'TypeScript')


class ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest=json.loads((r.HERE/'cards/manifest.json').read_text())

    def test_all_22_artifacts_have_only_self_contained_image_dependencies(self):
        self.assertEqual(len(self.manifest['cards']),22)
        for item in self.manifest['cards']:
            with self.subTest(card=item['file']):
                svg=ET.parse(r.HERE/'cards'/item['file']).getroot()
                for node in svg.iter():
                    self.assertNotIn(node.tag.rsplit('}',1)[-1],('script','foreignObject','iframe'))
                    for attr,value in node.attrib.items():
                        self.assertFalse(attr.lower().startswith('on'))
                        if attr.endswith('href'):
                            self.assertTrue(value.startswith(('data:','#')))

    def test_embedded_font_cmaps_match_exact_used_characters(self):
        import re
        for item in self.manifest['cards']:
            xml=(r.HERE/'cards'/item['file']).read_text(encoding='utf-8')
            encoded=re.findall(r'data:font/woff;base64,([A-Za-z0-9+/=]+)',xml)
            self.assertEqual(len(encoded),len(item['fonts']))
            for b64,(key,characters) in zip(encoded,item['fonts'].items()):
                f=TTFont(BytesIO(base64.b64decode(b64)))
                self.assertEqual(set(f.getBestCmap()),{ord(c) for c in characters},(item['file'],key))
                svg=ET.fromstring(xml)
                actual=set()
                for node in svg.iter('{http://www.w3.org/2000/svg}text'):
                    node_key='mono' if node.get('font-family')=='Fragment Mono' else node.get('font-weight','500')
                    if node_key==key: actual.update(ord(c) for c in (node.text or ''))
                self.assertEqual(set(f.getBestCmap()),actual)

    def test_static_artifacts_have_exact_fonts_and_no_motion_nodes(self):
        import re
        static=r.ROOT/'build/profile-static'
        if not static.exists(): self.skipTest('Render STATIC=1 into build/profile-static to check static artifacts')
        manifest=json.loads((static/'manifest.json').read_text())
        self.assertTrue(manifest['static'])
        for item in manifest['cards']:
            xml=(static/item['file']).read_text(encoding='utf-8')
            svg=ET.fromstring(xml)
            self.assertNotIn('@keyframes',xml)
            self.assertTrue(all(n.tag.rsplit('}',1)[-1] not in ('animate','animateMotion','animateTransform','set') for n in svg.iter()))
            encoded=re.findall(r'data:font/woff;base64,([A-Za-z0-9+/=]+)',xml)
            for b64,(key,chars) in zip(encoded,item['fonts'].items()):
                f=TTFont(BytesIO(base64.b64decode(b64)))
                actual=set()
                for n in svg.iter('{http://www.w3.org/2000/svg}text'):
                    node_key='mono' if n.get('font-family')=='Fragment Mono' else n.get('font-weight','500')
                    if node_key==key:actual.update(ord(c) for c in (n.text or ''))
                self.assertEqual(set(f.getBestCmap()),actual,(item['file'],key))

    def test_smil_timelines_are_well_formed(self):
        for item in self.manifest['cards']:
            svg=ET.parse(r.HERE/'cards'/item['file']).getroot()
            for node in svg.iter():
                if node.get('keyTimes'):
                    times=[float(x) for x in node.get('keyTimes').split(';')]
                    self.assertEqual(times[0],0)
                    self.assertEqual(times[-1],1)
                    self.assertEqual(times,sorted(times))
                    self.assertEqual(len(times),len(node.get('values').split(';')))

    def test_readme_links_resolve_to_generated_cards(self):
        import re
        readme=(r.ROOT/'README.md').read_text(encoding='utf-8')
        references=re.findall(r'src="\./(profile/cards/[^"]+)"',readme)
        self.assertEqual(len(references),22)
        self.assertTrue(all((r.ROOT/name).exists() for name in references))
        self.assertNotIn('&color=',readme)


if __name__=='__main__':
    unittest.main()
