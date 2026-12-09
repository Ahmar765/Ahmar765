#!/usr/bin/env python3
"""Render every README card with Python 3.12, fontTools and Pillow. No JS in SVGs.

GITHUB_TOKEN enables live GraphQL. STATIC=1 emits the completed, motionless scene.
PROFILE_OFFLINE=1 makes deterministic sample fixtures; PROFILE_DATE pins the day.
"""
from __future__ import annotations

import base64
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
from io import BytesIO
import json
import logging
import math
import os
from pathlib import Path
import random
import re
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageOps

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = Path(os.getenv('PROFILE_OUTPUT', str(HERE / 'cards'))).resolve()
STATIC = os.getenv('STATIC') == '1'
OFFLINE = os.getenv('PROFILE_OFFLINE') == '1'
TODAY = date.fromisoformat(os.getenv('PROFILE_DATE', date.today().isoformat()))
CFG = json.loads((HERE / 'config.json').read_text(encoding='utf-8'))
ICONS = json.loads((HERE / 'icons.json').read_text(encoding='utf-8'))
USER = CFG['username']
BG, BORDER, INK, MUTED = '#0F1012', '#26292E', '#F3EEE6', '#A29C94'
ORANGE, BUTTER, SAGE, BLUSH = '#FF8A3D', '#FFD45C', '#8FD694', '#FF9EB1'
ACCENTS = [ORANGE, BLUSH, SAGE, BUTTER]
HEAT = ['#1C1E22', '#2E4429', '#4C7A38', SAGE, BUTTER, ORANGE]
NS = 'http://www.w3.org/2000/svg'
ET.register_namespace('', NS)
FONT_FILES = {str(w): HERE / 'fonts' / f'bricolage-grotesque-latin-{w}-normal.woff' for w in (500, 700, 800)}
FONT_FILES['mono'] = HERE / 'fonts/fragment-mono-latin-400-normal.woff'
FONTS = {key: TTFont(path, recalcTimestamp=False) for key, path in FONT_FILES.items()}
logging.getLogger('fontTools.subset').setLevel(logging.ERROR)


def github_token():
    token = os.getenv('GITHUB_TOKEN') or os.getenv('GH_TOKEN')
    if token:
        return token.strip()
    try:
        result = subprocess.run(
            ['gh', 'auth', 'token'],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        pass
    return None


def request(url, payload=None):
    headers = {'User-Agent': f'{USER}-profile-cards', 'Accept': 'application/json'}
    token = github_token() if url.startswith('https://api.github.com/') else None
    if url == 'https://api.github.com/graphql':
        if not token:
            raise ValueError('GITHUB_TOKEN is required for GitHub GraphQL')
        headers['Authorization'] = 'Bearer ' + token
        headers['Content-Type'] = 'application/json'
    elif url.startswith('https://api.github.com/'):
        headers['Accept'] = 'application/vnd.github+json'
        if token:
            headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(url, data=json.dumps(payload).encode() if payload else None, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as response:
        return response.read()


def graphql(query, variables):
    result = json.loads(request('https://api.github.com/graphql', {'query': query, 'variables': variables}))
    if result.get('errors'):
        raise ValueError('GitHub GraphQL returned errors; check token permissions and username')
    if not result.get('data', {}).get('user'):
        raise ValueError('GitHub user was not found')
    return result['data']['user']


QUERY = '''query($login:String!,$after:String) {
  user(login:$login) {
    name createdAt avatarUrl followers { totalCount }
    pullRequests { totalCount } issues { totalCount }
    repositoriesContributedTo(contributionTypes:[COMMIT,PULL_REQUEST,ISSUE,REPOSITORY],includeUserRepositories:false) { totalCount }
    contributionsCollection {
      totalCommitContributions totalPullRequestContributions totalIssueContributions
      contributionCalendar { totalContributions weeks { contributionDays { date weekday contributionCount } } }
    }
    repositories(first:100,after:$after,privacy:PUBLIC,ownerAffiliations:OWNER,orderBy:{field:PUSHED_AT,direction:DESC}) {
      totalCount pageInfo { hasNextPage endCursor }
      nodes { name description url isFork stargazerCount pushedAt
        primaryLanguage { name color } languages(first:100) { edges { size node { name color } } }
      }
    }
  }
}'''


def sample_data():
    rng = random.Random(f'{USER}:{TODAY}:sample-v1')
    days = []
    for i in range(365):
        day = TODAY - timedelta(days=364-i)
        count = rng.choices([0, 1, 2, 4, 7, 12, 18], [35, 20, 17, 12, 8, 5, 3])[0]
        days.append({'date': day.isoformat(), 'count': count})
    return {'username':USER, 'source': 'sample', 'as_of': TODAY.isoformat(), 'days': days,
            'commits': 728, 'prs': 34, 'issues': 19, 'stars': 42, 'followers': 12,
            'repos': 16, 'contributed': 9, 'created': '2023-08-27',
            'languages': [{'name': n, 'bytes': b, 'color': c} for n, b, c in
                          [('Python', 390000, SAGE), ('JavaScript', 260000, BUTTER), ('TypeScript', 200000, BLUSH), ('Dart', 100000, ORANGE), ('PHP', 50000, MUTED)]],
            'projects': CFG['projects']}


class CalendarParser(HTMLParser):
    """Read GitHub contribution calendar cells and their tooltip counts."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells = {}
        self.tips = {}
        self.tip_id = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        day = attrs.get('data-date')
        if day and 'data-level' in attrs:
            self.cells[day] = {
                'date': day,
                'count': int(attrs['data-count']) if 'data-count' in attrs else None,
                'id': attrs.get('id', ''),
            }
        if tag == 'tool-tip' and attrs.get('for'):
            self.tip_id = attrs['for']
            self.tips[self.tip_id] = ''

    def handle_data(self, value):
        if self.tip_id:
            self.tips[self.tip_id] += value

    def handle_endtag(self, tag):
        if tag == 'tool-tip':
            self.tip_id = None

    def days(self):
        result = []
        for day in sorted(self.cells.values(), key=lambda item: item['date']):
            count = day['count']
            if count is None:
                tip = self.tips.get(day['id'], '').strip()
                match = re.match(r'([\d,]+) contributions?\b', tip, re.I)
                if match:
                    count = int(match[1].replace(',', ''))
                elif re.match(r'No contributions?\b', tip, re.I):
                    count = 0
                else:
                    raise ValueError(f'Missing contribution count for {day["date"]}')
            result.append({'date': day['date'], 'count': count})
        if not result:
            raise ValueError('No contribution days found')
        return result


LANG_COLORS = {
    'JavaScript': '#f1e05a', 'TypeScript': '#3178c6', 'Python': '#3572A5', 'PHP': '#4F5D95',
    'Dart': '#00B4AB', 'HTML': '#e34c26', 'CSS': '#663399', 'Rust': '#dea584',
    'Shell': '#89e051', 'Go': '#00ADD8', 'Java': '#b07219', 'C++': '#f34b7d',
    'C': '#555555', 'C#': '#178600', 'Ruby': '#701516', 'Kotlin': '#A97BFF',
    'Swift': '#F05138', 'PowerShell': '#012456', 'Dockerfile': '#384d54',
}


def fetch_public_data(cached_data=None):
    """Fetch public live stats via GitHub REST API and contributions HTML when GraphQL is unavailable."""
    user = json.loads(request(f'https://api.github.com/users/{USER}').decode('utf-8'))
    repos = []
    page = 1
    while True:
        batch = json.loads(request(f'https://api.github.com/users/{USER}/repos?per_page=100&type=owner&sort=pushed&page={page}').decode('utf-8'))
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    parser = CalendarParser()
    parser.feed(request(f'https://github.com/users/{USER}/contributions').decode('utf-8'))
    days = parser.days()
    known_colors = {l['name']: l['color'] for l in (cached_data or {}).get('languages', []) if l.get('name') and l.get('color')}
    langs = Counter()
    for repo in repos:
        if repo.get('fork'):
            continue
        try:
            repo_langs = json.loads(request(repo['languages_url']).decode('utf-8'))
            for name, size in repo_langs.items():
                langs[name] += size
        except (urllib.error.URLError, ValueError, KeyError, OSError):
            if repo.get('language'):
                langs[repo['language']] += max(1, repo.get('size', 1) * 1024)
    if not langs and cached_data:
        for item in cached_data.get('languages', []):
            langs[item['name']] = item['bytes']
    prs = cached_data.get('prs', 0) if cached_data else 0
    issues = cached_data.get('issues', 0) if cached_data else 0
    try:
        prs = json.loads(request(f'https://api.github.com/search/issues?q=author:{USER}+type:pr&per_page=1').decode('utf-8'))['total_count']
        issues = json.loads(request(f'https://api.github.com/search/issues?q=author:{USER}+type:issue&per_page=1').decode('utf-8'))['total_count']
    except (urllib.error.URLError, ValueError, KeyError, OSError):
        pass
    data = {
        'username': USER, 'source': 'live', 'as_of': TODAY.isoformat(), 'days': days,
        'commits': sum(d['count'] for d in days), 'prs': prs, 'issues': issues,
        'stars': sum(r.get('stargazers_count', 0) for r in repos),
        'followers': user['followers'], 'repos': user['public_repos'],
        'contributed': (cached_data or {}).get('contributed', 0),
        'created': user['created_at'][:10],
        'languages': [{'name': n, 'bytes': b, 'color': known_colors.get(n) or LANG_COLORS.get(n) or MUTED} for n, b in langs.most_common()],
        'projects': [],
    }
    for chosen in CFG['projects'][:4]:
        latest = next((r for r in repos if r['name'] == chosen['name']), {})
        merged = {**chosen}
        if latest:
            merged['description'] = latest.get('description') or chosen.get('description')
            merged['pushed_at'] = latest.get('pushed_at') or chosen.get('pushed_at')
            merged['stargazerCount'] = latest.get('stargazers_count', 0)
            if latest.get('language'):
                merged['language'] = latest['language']
        data['projects'].append(merged)
    return data


def fetch_data():
    token = github_token()
    if not OFFLINE and token:
        try:
            raw = graphql(QUERY, {'login': USER, 'after': None})
            repos = raw['repositories']['nodes'][:]
            page = raw['repositories']['pageInfo']
            while page['hasNextPage']:
                # Only repository fields need pagination; totals remain from the initial response.
                more = graphql(QUERY, {'login': USER, 'after': page['endCursor']})
                repos += more['repositories']['nodes']
                page = more['repositories']['pageInfo']
            collection = raw['contributionsCollection']
            langs, colors = Counter(), {}
            for repo in repos:
                if repo['isFork']:
                    continue
                for edge in repo['languages']['edges']:
                    langs[edge['node']['name']] += edge['size']
                    colors[edge['node']['name']] = edge['node'].get('color') or MUTED
            data = {'username':USER, 'source': 'live', 'as_of': TODAY.isoformat(),
                    'days': [{'date': d['date'], 'count': d['contributionCount']} for week in collection['contributionCalendar']['weeks'] for d in week['contributionDays']],
                    'commits': collection['totalCommitContributions'], 'prs': raw['pullRequests']['totalCount'],
                    'issues': raw['issues']['totalCount'], 'stars': sum(r['stargazerCount'] for r in repos),
                    'followers': raw['followers']['totalCount'], 'repos': raw['repositories']['totalCount'],
                    'contributed': raw['repositoriesContributedTo']['totalCount'], 'created': raw['createdAt'][:10],
                    'languages': [{'name': n, 'bytes': b, 'color': colors[n]} for n, b in langs.most_common()],
                    # Keep link destinations stable: the workflow commits cards only, not README.
                    'projects': []}
            for chosen in CFG['projects'][:4]:
                latest=next((r for r in repos if r['name']==chosen['name']),{})
                merged={**chosen,**latest}
                merged['description']=latest.get('description') or chosen.get('description')
                data['projects'].append(merged)
            if not data['days'] or any(d['count'] < 0 for d in data['days']):
                raise ValueError('Invalid contribution calendar')
            return data
        except (urllib.error.URLError, ValueError, KeyError, OSError) as error:
            print(f'GraphQL unavailable ({type(error).__name__}); falling back to public GitHub API.')
    cached = HERE / 'cards/data.json'
    cached_data = None
    if not OFFLINE and cached.exists():
        loaded = json.loads(cached.read_text(encoding='utf-8'))
        if loaded.get('username') == USER and loaded.get('source') in ('live', 'cached'):
            cached_data = loaded
    if not OFFLINE:
        try:
            return fetch_public_data(cached_data)
        except (urllib.error.URLError, ValueError, KeyError, OSError) as error:
            print(f'Public GitHub API unavailable ({type(error).__name__}); using a labelled fallback.')
    if cached_data is not None:
        cached_data['source'] = 'cached'
        return cached_data
    print('SAMPLE DATA: no live GitHub response. Set GITHUB_TOKEN for actual statistics.')
    return sample_data()


class AchievementParser(HTMLParser):
    """GitHub currently exposes each badge name and unlocked tier in image alt text."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.badges = {}
        self.pending = None
        self.capturing = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        alt = attrs.get('alt', '')
        if tag == 'img' and ('achievement' in alt.lower() or '/achievements/' in attrs.get('src', '')):
            name = re.sub(r'(?i)^achievement:\s*', '', alt).strip()
            if not name or name.lower() in ('achievement', 'achievements'):
                return
            match = re.search(r'(?i)(?:x|tier\s*)(\d+)', name)
            tier = int(match.group(1)) if match else 1
            name = re.sub(r'(?i)\s*(?:x|tier\s*)\d+.*$', '', name).strip()
            self.badges[name] = max(self.badges.get(name, 1), tier)
            self.pending = name
        if self.pending and tag == 'span' and 'achievement' in attrs.get('class', '').lower():
            self.capturing = True

    def handle_data(self, data):
        if self.pending and self.capturing:
            match = re.fullmatch(r'\s*x(\d+)\s*', data)
            if match:
                self.badges[self.pending] = int(match.group(1))

    def handle_endtag(self, tag):
        if tag == 'span':
            self.capturing = False


def fetch_achievements():
    if not OFFLINE:
        try:
            content = request(f'https://github.com/{USER}?tab=achievements').decode()
            if 'captcha' in content.lower() or 'Sign in to GitHub' in content[:1000]:
                raise ValueError('Profile response is not an achievements page')
            parser = AchievementParser()
            parser.feed(content)
            if parser.badges:
                return {'source': 'live', 'badges': [{'name': n, 'tier': t} for n, t in parser.badges.items()]}
        except (urllib.error.URLError, ValueError, OSError):
            pass
    return {'source': 'sample', 'badges': [{'name': n, 'tier': t} for n, t in [('Pull Shark', 2), ('Quickdraw', 1), ('YOLO', 1), ('Pair Extraordinaire', 3), ('Starstruck', 1), ('Galaxy Brain', 2)]]}


def fetch_avatar():
    target = HERE / 'avatar.png'
    if not OFFLINE:
        try:
            blob = request(f'https://avatars.githubusercontent.com/{USER}?s=256')
            image = Image.open(BytesIO(blob)).convert('RGB')
            image = ImageOps.fit(image, (256, 256))
            # The source asset is intentionally not modified by the daily workflow.
            return image, 'GitHub avatar'
        except (urllib.error.URLError, ValueError, OSError):
            pass
    if target.exists():
        return Image.open(target).convert('RGB'), 'Saved GitHub avatar'
    image = Image.new('RGB', (256, 256), BG)
    draw = ImageDraw.Draw(image)
    draw.ellipse((16, 16, 240, 240), fill=ORANGE)
    draw.text((100, 115), USER[:2].upper(), fill=BG)
    return image, 'Sample monogram avatar'


@lru_cache(maxsize=8192)
def width(value, size, font='500'):
    f = FONTS[font]
    cmap = f.getBestCmap()
    missing = set(value) - {chr(c) for c in cmap}
    if missing:
        raise ValueError(f'Unsupported font characters: {missing!r}')
    return sum(f['hmtx'][cmap[ord(c)]][0] for c in value) / f['head'].unitsPerEm * size


def wrap(value, max_width, size, font='500', lines=None):
    words = str(value).split()
    result, current = [], ''
    for word in words:
        candidate = (current + ' ' + word).strip()
        if width(candidate, size, font) > max_width and current:
            result.append(current)
            current = word
        else:
            current = candidate
        # A repo name or URL can be a single long token.
        while width(current, size, font) > max_width:
            cut = len(current)-1
            while cut > 1 and width(current[:cut], size, font) > max_width:
                cut -= 1
            result.append(current[:cut])
            current = current[cut:]
    if current:
        result.append(current)
    if lines and len(result) > lines:
        result = result[:lines]
        last = result[-1]
        while width(last + '…', size, font) > max_width:
            last = last[:-1]
        result[-1] = last + '…'
    return result


def attrs(**values):
    return ' '.join(f'{k.replace("_", "-")}="{escape(str(v), quote=True)}"' for k, v in values.items() if v is not None)


def rect(x, y, w, h, fill, rx=0, **kw):
    return f'<rect {attrs(x=x,y=y,width=w,height=h,fill=fill,rx=rx,**kw)}/>'


def circle(x, y, r, fill, **kw):
    return f'<circle {attrs(cx=x,cy=y,r=r,fill=fill,**kw)}/>'


def path(d, fill='none', **kw):
    return f'<path {attrs(d=d,fill=fill,**kw)}/>'


def poly(points, fill, **kw):
    return f'<polygon {attrs(points=" ".join(f"{x:.2f},{y:.2f}" for x,y in points),fill=fill,**kw)}/>'


def smil(attribute, values, dur, **kw):
    return f'<animate {attrs(attributeName=attribute,values=values,dur=f"{dur}s",repeatCount="indefinite",**kw)}/>'


def group(content, **kw):
    return f'<g {attrs(**kw)}>{content}</g>'


def logo(slug, x, y, size=24, color=None, dark=False):
    item = ICONS[slug]
    tint = color or '#' + item['hex']
    if dark and color is None:
        rgb = tuple(int(item['hex'][i:i+2], 16) for i in (0, 2, 4))
        if sum(rgb)/3 > 155:
            tint = '#' + ''.join(f'{int(c*.48):02x}' for c in rgb)
    return group(path(item['path'], tint), transform=f'translate({x} {y}) scale({size/24})')


CSS = '''
text{font-kerning:none;font-variant-ligatures:none;font-feature-settings:"kern" 0,"liga" 0}
.still{display:none}.motion .spin{animation:spin 22s linear infinite;transform-box:fill-box;transform-origin:center}
.motion .float{animation:float 5s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
.motion .grow{animation:grow 8s cubic-bezier(.2,.7,.2,1) infinite;transform-box:fill-box;transform-origin:center bottom}
.motion .pop{animation:pop 8s ease infinite;transform-box:fill-box;transform-origin:center}
.motion .shine{animation:shine 6s ease-in-out infinite}
.motion .flip{animation:flip 6s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
.motion .pulse{animation:pulse 2s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
.motion .tile{animation:tile 14s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
.motion .photo{animation:photo 14s ease infinite}
.motion .scan{animation:scan 14s ease-in-out infinite}
.motion .message{animation:message 22s ease-in-out infinite;animation-delay:var(--delay)}
.motion .typing{animation:typing 22s linear infinite;animation-delay:var(--delay)}
.motion .dot{animation:dot .7s ease-in-out infinite;animation-delay:var(--bounce)}
.motion .cell{animation:clear 16s linear infinite;transform-box:fill-box;transform-origin:center}
.motion .turntable{animation:metal 8s ease-in-out infinite}
.motion .role{animation:role 16s steps(1) infinite,typeclip 4s steps(28) infinite;animation-delay:var(--delay),0s}
.motion .typewipe{animation:typewipe 4s steps(28) infinite}
.motion .footer-type{animation:typeclip 12s steps(68) infinite}
.motion .cursor{animation:blink .8s steps(1) infinite}
.motion .drop{animation:drop 8s ease infinite;animation-delay:var(--delay);transform-box:fill-box;transform-origin:center}
.motion .badge{animation:badge 12s ease infinite;animation-delay:var(--delay);animation-fill-mode:backwards;transform-box:fill-box;transform-origin:center}
.motion .lift{animation:lift 8s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes float{50%{transform:translateY(-7px)}}
@keyframes grow{0%,6%{transform:scaleY(.02)}20%,90%,100%{transform:scaleY(1)}}
@keyframes pop{0%,12%{opacity:0;transform:translateY(12px)}24%,100%{opacity:1;transform:translateY(0)}}
@keyframes shine{0%,25%{transform:translateX(-1400px)}70%,100%{transform:translateX(1400px)}}
@keyframes flip{0%,65%,100%{transform:scaleX(1)}78%{transform:scaleX(.07)}90%{transform:scaleX(1)}}
@keyframes pulse{50%{opacity:.55;transform:scale(.94)}}
@keyframes tile{0%,4%{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r))}20%,64%{opacity:1;transform:translate(0,0) rotate(0)}72%{opacity:0;transform:translate(0,0)}84%,100%{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r))}}
@keyframes photo{0%,23%{opacity:0}31%,65%{opacity:1}76%,100%{opacity:0}}
@keyframes scan{0%,38%{transform:translateY(-280px);opacity:0}42%{opacity:.6}58%{transform:translateY(280px);opacity:0}100%{opacity:0}}
@keyframes message{0%,5%{opacity:0;transform:translateY(6px)}7%,84%{opacity:1;transform:translateY(0)}90%,100%{opacity:0}}
@keyframes typing{0%,4%{opacity:1}5%,100%{opacity:0}}
@keyframes dot{50%{transform:translateY(-4px)}}
@keyframes tetris{0%,1%{opacity:0;transform:translateY(-200px)}3%{opacity:1;transform:translateY(5px)}4%,67%{opacity:1;transform:translateY(0) scale(1)}70%{opacity:1;transform:scale(1.25)}74%,100%{opacity:0;transform:scale(.1)}}
@keyframes clear{0%,76%{opacity:1;transform:scale(1)}80%{opacity:1;transform:scale(1.25)}88%,100%{opacity:0;transform:scale(.1)}}
@keyframes metal{0%,100%{transform:translateX(-18px)}50%{transform:translateX(18px)}}
@keyframes role{0%,24.99%{opacity:1}25%,100%{opacity:0}}
@keyframes typewipe{0%{transform:scaleX(0)}70%,90%{transform:scaleX(1)}100%{transform:scaleX(0)}}
@keyframes typeclip{0%{clip-path:inset(0 100% 0 0)}70%,90%{clip-path:inset(0 0 0 0)}100%{clip-path:inset(0 100% 0 0)}}
@keyframes blink{50%{opacity:0}}
@keyframes drop{0%,5%{opacity:0;transform:translateY(-65px)}22%,100%{opacity:1;transform:translateY(0)}}
@keyframes lift{45%,70%{transform:translateY(-14px)}0%,25%,100%{transform:translateY(0)}}
@keyframes badge{0%,5%{opacity:0;transform:translateY(-35px) rotate(-50deg) scale(.8)}22%,100%{opacity:1;transform:translateY(0) rotate(0) scale(1)}}
@media(prefers-reduced-motion:reduce){.motion{display:none}.still{display:inline}*{animation:none!important;transition:none!important}}
'''

DEFS = f'''
<linearGradient id="ring"><stop stop-color="{ORANGE}"/><stop offset=".5" stop-color="{BUTTER}"/><stop offset="1" stop-color="{SAGE}"/></linearGradient>
<linearGradient id="gold"><stop stop-color="#6F491C"/><stop offset=".18" stop-color="#C7973C"/><stop offset=".42" stop-color="#FFF0AA"/><stop offset=".65" stop-color="#D6A342"/><stop offset=".83" stop-color="#FFE9A1"/><stop offset="1" stop-color="#936225"/></linearGradient>
<linearGradient id="silver"><stop stop-color="#64676B"/><stop offset=".35" stop-color="#F3EEE6"/><stop offset=".65" stop-color="#96989D"/><stop offset="1" stop-color="#D9D7D0"/></linearGradient>
<linearGradient id="bronze"><stop stop-color="#67442E"/><stop offset=".35" stop-color="#E8B08A"/><stop offset=".65" stop-color="#A37050"/><stop offset="1" stop-color="#DDA17B"/></linearGradient>
<radialGradient id="ball" cx="30%" cy="22%" r="78%"><stop stop-color="#FFFFFF"/><stop offset=".5" stop-color="#EEE7DD"/><stop offset=".82" stop-color="#C8BEAF"/><stop offset="1" stop-color="#8E8375"/></radialGradient>
<linearGradient id="wall" x2="0" y2="1"><stop stop-color="{ORANGE}"/><stop offset="1" stop-color="#713B22"/></linearGradient>
<linearGradient id="shine"><stop stop-color="#FFFFFF" stop-opacity="0"/><stop offset=".5" stop-color="#FFFFFF" stop-opacity=".16"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></linearGradient>
<filter id="shadow" x="-60%" y="-60%" width="220%" height="240%"><feDropShadow dx="0" dy="6" stdDeviation="5" flood-color="#000000" flood-opacity=".35"/></filter>
<filter id="glow" x="-30%" y="-200%" width="160%" height="500%"><feDropShadow dx="0" dy="0" stdDeviation="3" flood-color="{ORANGE}" flood-opacity=".8"/></filter>
'''


class Card:
    def __init__(self, name, title, height, w=1280, fill=BG, source=None):
        self.name, self.title, self.w, self.h, self.fill = name, title, w, height, fill
        self.parts, self.defs = [], [DEFS]
        self.chars = {key: set() for key in FONTS}
        self.boxes = []
        self.source = source

    def add(self, *items):
        self.parts.extend(items)

    def text(self, x, y, value, size=20, color=INK, font='500', anchor='start', **kw):
        value = str(value)
        self.chars[font].update(value)
        measured = width(value, size, font)
        left = x if anchor == 'start' else x-measured if anchor == 'end' else x-measured/2
        self.boxes.append({'text': value, 'x': round(left, 2), 'y': y, 'width': round(measured, 2), 'size': size})
        return f'<text {attrs(x=x,y=y,fill=color,font_size=size,font_family="Fragment Mono" if font=="mono" else "Bricolage Grotesque",font_weight="400" if font=="mono" else font,text_anchor=anchor,**kw)}>{escape(value)}</text>'

    def heading(self, number, title, eyebrow, source=None):
        self.add(self.text(40, 43, f'{number} / {eyebrow.upper()}', 12, ORANGE, 'mono'),
                 self.text(40, 85, title, 34, INK, '800'))
        if source or self.source:
            self.add(self.text(self.w-36, 42, source or self.source, 11, MUTED, 'mono', 'end'))

    def save(self):
        scene = ''.join(self.parts)
        frozen = ET.fromstring(f'<g xmlns="{NS}">{scene}</g>')
        def freeze(node):
            for child in list(node):
                tag = child.tag.rsplit('}', 1)[-1]
                classes = child.get('class', '').split()
                if tag in ('animate', 'animateTransform', 'animateMotion', 'set') or 'motion-only' in classes:
                    node.remove(child)
                else:
                    freeze(child)
        freeze(frozen)
        still = ''.join(ET.tostring(child, encoding='unicode') for child in frozen)
        if STATIC:
            self.chars={key:set() for key in FONTS}
            for node in frozen.iter(f'{{{NS}}}text'):
                key='mono' if node.get('font-family')=='Fragment Mono' else node.get('font-weight','500')
                self.chars[key].update(node.text or '')
        css = ''
        for key, chars in self.chars.items():
            if not chars:
                continue
            f = TTFont(FONT_FILES[key], recalcTimestamp=False)
            options = subset.Options()
            options.recalc_timestamp = False
            options.layout_features = []
            options.bidi_closure = False
            sub = subset.Subsetter(options=options)
            sub.populate(unicodes=[ord(c) for c in chars])
            sub.subset(f)
            f.flavor = 'woff'
            stream = BytesIO()
            f.save(stream)
            family = 'Fragment Mono' if key == 'mono' else 'Bricolage Grotesque'
            weight = '400' if key == 'mono' else key
            css += f'@font-face{{font-family:"{family}";font-weight:{weight};font-style:normal;src:url(data:font/woff;base64,{base64.b64encode(stream.getvalue()).decode()}) format("woff");}}\n'
        if STATIC:
            # Keeping only non-motion CSS also makes the static file independently inspectable.
            contents = group(still, **{'class': 'final'})
            css += 'text{font-kerning:none;font-variant-ligatures:none;font-feature-settings:"kern" 0,"liga" 0}'
        else:
            contents = group(scene, **{'class': 'motion'}) + group(still, **{'class': 'still'})
            css += CSS
        svg = f'<svg xmlns="{NS}" width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" role="img" aria-labelledby="title desc"><title id="title">{escape(self.title)}</title><desc id="desc">{escape(self.title)}. {escape(self.source or "")} Reduced motion shows the completed scene.</desc><defs>{"".join(self.defs)}<clipPath id="card-clip">{rect(1,1,self.w-2,self.h-2,"white",18)}</clipPath></defs><style>{css}</style>{rect(.5,.5,self.w-1,self.h-1,self.fill,18,stroke=BORDER)}<g clip-path="url(#card-clip)">{contents}</g></svg>\n'
        ET.fromstring(svg)
        (OUT / f'{self.name}.svg').write_text(svg, encoding='utf-8')
        return {'file': self.name+'.svg', 'width': self.w, 'height': self.h, 'text': self.boxes,
                'fonts': {k: ''.join(sorted(v)) for k, v in self.chars.items() if v}}


def source_label(data):
    return ('LIVE GITHUB' if data['source'] == 'live' else 'CACHED GITHUB' if data['source'] == 'cached' else 'SAMPLE DATA') + ' · ' + data['as_of']


def header(data, avatar):
    c = Card('01-header', f'{CFG["name"]} · {CFG["role"]}', 570, source=source_label(data))
    image, avatar_source = avatar
    image = ImageOps.fit(image, (256, 256))
    buf = BytesIO()
    image.save(buf, format='PNG')
    uri = 'data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode()
    c.defs += ['<clipPath id="portrait">'+circle(236, 275, 119, 'white')+'</clipPath>',
               '<clipPath id="role-window">'+rect(0, -27, 690, 38, 'white', **{'class':'typewipe'})+'</clipPath>']
    c.add(c.text(40, 42, '01 / THE PERSON BEHIND THE COMMITS', 12, ORANGE, 'mono'),
          c.text(1240, 42, source_label(data), 11, MUTED, 'mono', 'end'))
    # Weekly halo uses the same exact daily counts as the grid.
    totals = [sum(d['count'] for d in data['days'][i:i+7]) for i in range(0,len(data['days']),7)][-52:]
    totals = [0]*(52-len(totals))+totals
    max_total = max(totals, default=1) or 1
    for i, total in enumerate(totals):
        a = math.tau*i/52-math.pi/2
        length = 7+20*total/max_total
        r1, r2 = 143, 143+length
        c.add(path(f'M{236+math.cos(a)*r1:.2f} {275+math.sin(a)*r1:.2f}L{236+math.cos(a)*r2:.2f} {275+math.sin(a)*r2:.2f}', stroke=HEAT[min(5,math.ceil(total/max_total*5))], stroke_width=4, stroke_linecap='round'))
    c.add(circle(236,275,130,'none',stroke='url(#ring)',stroke_width=5,stroke_dasharray='230 25 100 35',**{'class':'spin'}),
          circle(236,275,195,'none',stroke=BORDER,stroke_dasharray='4 9'))
    rng = random.Random(765)
    tiles = []
    # 24 x 24 sampling clipped to a disk produces 448 independent colour tiles.
    for row in range(24):
        for col in range(24):
            xx, yy = (col+.5)*10-120, (row+.5)*10-120
            if xx*xx+yy*yy > 119**2:
                continue
            color = image.getpixel((min(255,int((col+.5)*256/24)),min(255,int((row+.5)*256/24))))
            tiles.append(rect(116+col*10,155+row*10,10.5,10.5,'#'+''.join(f'{v:02x}' for v in color),1,
                              style=f'--dx:{rng.randint(-290,290)}px;--dy:{rng.randint(-220,220)}px;--r:{rng.randint(-220,220)}deg',**{'class':'tile'}))
    c.add(group(''.join(tiles),**{'class':'motion-only'}),
          group(f'<image x="117" y="156" width="238" height="238" href="{uri}" class="photo"/>'+rect(105,210,265,26,'url(#shine)',**{'class':'scan motion-only'}),clip_path='url(#portrait)'))
    orbit = []
    for i, slug in enumerate(['flutter','react','python','php','git','javascript','docker','firebase']):
        a = math.tau*i/8
        x,y=236+195*math.cos(a),275+195*math.sin(a)
        orbit.append(circle(x,y,20,'#191B1F',stroke=BORDER)+logo(slug,x-10,y-10,20,color=INK))
    c.add(group(''.join(orbit),**{'class':'spin'}),rect(175,408,122,28,'#17251D',14),circle(191,422,4,SAGE),c.text(202,426,'BUILDING',10,SAGE,'mono'))
    c.add(c.text(483,122,'~/github $ whoami',18,ORANGE,'mono'),
          c.text(478,207,CFG['name'],min(70,700/width(CFG['name'],1,'800')),INK,'800'))
    roles = CFG.get('roles',[CFG['role'],'Mobile app developer','Backend builder','Practical problem solver'])[:4]
    role_nodes = []
    for i, role in enumerate(roles):
        text = c.text(0,0,role,24,ORANGE,'mono')
        if i:
            text=group(text,**{'class':'motion-only'})
        role_nodes.append(group(text,style=f'--delay:-{16-i*4}s',**{'class':'role'}))
    c.add(group(group(''.join(role_nodes),clip_path='url(#role-window)'),transform='translate(483 255)'),
          rect(483+min(650,width(roles[0],24,'mono'))+10,233,12,28,ORANGE,**{'class':'cursor'}))
    # Intentionally omit college, years and location per the owner's instruction.
    for i, (label, body) in enumerate([('BUILD','Mobile apps, web interfaces & backend systems'),('STACK','Flutter · React Native · React · PHP · Python'),('LEARN',CFG.get('learning') or 'Learning through hands-on projects')]):
        y=310+i*35
        c.add(path(f'M484 {y-8}l5 5-5 5m10-10l5 5-5 5',stroke=[ORANGE,BUTTER,SAGE][i],stroke_width=1.5),
              c.text(511,y,label,11,MUTED,'mono'),c.text(575,y,body,17,INK,'500'))
    metrics=[('FOLLOWERS',data['followers']),('STARS',data['stars']),('PUBLIC REPOS',data['repos']),('THIS YEAR',sum(d['count'] for d in data['days']))]
    for i,(label,val) in enumerate(metrics):
        x=483+i*184
        c.add(c.text(x,459,f'{val:,}',35,ACCENTS[i],'800'),c.text(x,483,label,10,MUTED,'mono'))
    c.add(path('M40 518H1240',stroke=BORDER),c.text(40,547,'OPEN SOURCE / BUILT WITH INTENTION',11,MUTED,'mono'),
          c.text(1240,547,avatar_source,11,MUTED,'mono','end'))
    return c


def about():
    c=Card('02-about','About · a conversation in commits',800)
    c.heading('02','A little context.','ABOUT / CHAT.LOG')
    # Mini avatar uses an embedded copy, never a remote SVG image dependency.
    image,_=fetch_avatar_cached
    buf=BytesIO(); ImageOps.fit(image,(40,40)).save(buf,format='PNG')
    c.add(f'<image x="41" y="112" width="40" height="40" href="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"/>',
          circle(83,148,5,SAGE,stroke=BG,stroke_width=2),c.text(99,131,CFG['name'],16,INK,'700'),
          c.text(99,151,'online · usually replies in a commit',12,MUTED,'mono'),path('M40 173H1240',stroke=BORDER))
    messages=[('What do you build?',False),('Mobile apps, web interfaces & backend systems.',True),
              ('Your everyday stack?',False),('Flutter, React Native, React, PHP & Python.',True),
              ('What are you working on?',False),('Practical products, useful tools & better workflows.',True),
              ('Best way to reach you?',False),('Email or LinkedIn. Links are just below.',True)]
    for i,(msg,mine) in enumerate(messages):
        y=194+i*70
        w=width(msg,20,'500')+40
        x=1240-w if mine else 40
        delay=i*1.9
        typing=''.join(group(circle(x+18+j*13,y+24,3,BG if mine else MUTED),style=f'--bounce:{j*.15}s',**{'class':'dot'}) for j in range(3))
        typing_times=f'0;{max(.001,delay/22):.5f};{(delay+.85)/22:.5f};{(delay+1)/22:.5f};1'
        c.add(group(rect(x,y,72,45,ORANGE if mine else '#202328',15)+typing+smil('opacity','0;1;1;0;0',22,keyTimes=typing_times,calcMode='discrete'),opacity='0',**{'class':'motion-only'}))
        bubble=rect(x,y,w,49,ORANGE if mine else '#202328',15)+c.text(x+20,y+32,msg,20,BG if mine else INK)
        bubble_times=f'0;{(delay+1)/22:.5f};{(delay+1.25)/22:.5f};.91;.95;1'
        c.add(group(bubble+smil('opacity','0;0;1;1;0;0',22,keyTimes=bubble_times)))
    c.add(c.text(40,774,'COMMIT SMALL. KEEP BUILDING.',11,MUTED,'mono'))
    return c


def tech():
    c=Card('03-tech','Tech orbit · 36 tools across three rings',570)
    c.heading('03','The tools around the work.','CORE SKILLS + ECOSYSTEM')
    groups=CFG['tools']
    for ri, tools in enumerate(groups):
        cx,cy=232+408*ri,284
        c.add(c.text(cx,136,['MOBILE & INTERFACES','BACKENDS & DATA','DELIVERY & TOOLING'][ri],13,[ORANGE,SAGE,BUTTER][ri],'mono','middle'))
        c.defs += [f'<clipPath id="back{ri}">'+rect(cx-188,cy-120,376,120,'white')+'</clipPath>',
                   f'<clipPath id="front{ri}">'+rect(cx-188,cy,376,120,'white')+'</clipPath>']
        balls=[]
        for j,slug in enumerate(tools):
            phase=j*math.tau/len(tools)
            angles=[phase+(-1 if ri%2 else 1)*math.tau*k/32 for k in range(33)]
            positions=';'.join(f'{150*math.cos(a):.2f} {61*math.sin(a):.2f}' for a in angles)
            scales=';'.join(f'{.75+.25*math.sin(a):.3f}' for a in angles)
            opacity=';'.join(f'{.65+.35*(math.sin(a)+1)/2:.3f}' for a in angles)
            orb=circle(0,0,29,'url(#ball)',stroke='#B7AD9E',stroke_width=.7,filter='url(#shadow)')+path('M-16-17Q-5-27 10-21',stroke='white',stroke_width=3,stroke_linecap='round',opacity='.85')+logo(slug,-12,-12,24,dark=True)
            scale=group(orb+f'<animateTransform attributeName="transform" type="scale" values="{scales}" dur="{32+ri*4}s" repeatCount="indefinite"/>',transform=f'scale({.75+.25*math.sin(phase):.3f})')
            ball=group(scale+f'<animateTransform attributeName="transform" type="translate" values="{positions}" dur="{32+ri*4}s" repeatCount="indefinite"/>'+smil('opacity',opacity,32+ri*4),transform=f'translate({150*math.cos(phase):.2f} {61*math.sin(phase):.2f})',opacity=.65+.35*(math.sin(phase)+1)/2)
            balls.append(ball)
        orbit=group(''.join(balls),transform=f'translate({cx} {cy})')
        c.add(group(orbit,clip_path=f'url(#back{ri})'),f'<ellipse cx="{cx}" cy="{cy}" rx="150" ry="61" fill="none" stroke="#343631" stroke-width="1.5"/>',
              c.text(cx,cy+7,['01','02','03'][ri],44,'#292B2C','800','middle'),group(orbit,clip_path=f'url(#front{ri})'))
        for j,slug in enumerate(tools):
            col,row=j%3,j//3
            x=cx-167+col*115; y=406+row*31
            c.add(logo(slug,x,y-13,14,color=MUTED),c.text(x+21,y,CFG.get('tool_labels',{}).get(slug,slug),11,MUTED,'mono'))
    c.add(c.text(40,548,'CORE: FLUTTER · REACT NATIVE · REACT · PHP · PYTHON / OTHER TOOLS: ECOSYSTEM INVENTORY',11,MUTED,'mono'))
    return c


def rank(data):
    score=math.log1p(data['commits'])*5+math.log1p(data['stars'])*7+math.log1p(data['prs'])*5+math.log1p(data['followers'])*4
    return next((label for limit,label in [(130,'S'),(110,'A+'),(90,'A'),(70,'A-'),(50,'B+')] if score>=limit),'B')


def stats(data):
    c=Card('04-stats','GitHub stats · log-scaled isometric bars',470,630,source=source_label(data))
    c.heading('04A','Work, in numbers.','GITHUB / STATS')
    c.add(c.text(40,113,'COMMITS: 12 MONTHS / OTHER METRICS: TOTAL',10,MUTED,'mono'))
    values=[('Commits',data['commits']),('PRs',data['prs']),('Issues',data['issues']),('Stars',data['stars'])]
    maximum=max(math.log1p(v) for _,v in values) or 1
    c.add(poly([(35,344),(355,344),(392,320),(72,320)],'#1D2024',stroke=BORDER))
    for i,(label,val) in enumerate(values):
        x=56+i*77; base=330; h=24+128*math.log1p(val)/maximum
        body=rect(x,base-h,40,h,ACCENTS[i])+poly([(x+40,base-h),(x+52,base-h-9),(x+52,base-9),(x+40,base)],ACCENTS[i],opacity='.5')+poly([(x,base-h),(x+12,base-h-9),(x+52,base-h-9),(x+40,base-h)],INK,opacity='.4')
        c.add(group(body,**{'class':'grow'}),group(c.text(x+20,base-h-23,str(val),19,INK,'700','middle'),**{'class':'pop'}),c.text(x+20,374,label,12,MUTED,'mono','middle'))
    coin=circle(493,246,64,'#714D20')+f'<ellipse cx="493" cy="237" rx="64" ry="67" fill="url(#gold)" stroke="#F4D580" stroke-width="2"/>'+circle(493,237,52,'none',stroke='#8A632D',stroke_width=2)+c.text(493,253,rank(data),42,'#4A3318','800','middle')
    c.add(group(coin,**{'class':'flip'}),c.text(493,337,'LOCAL RANK',11,BUTTER,'mono','middle'),
          c.text(40,417,f'{data["contributed"]} repositories contributed to',15,INK),c.text(40,444,'Rank is a local heuristic, not a GitHub award.',10,MUTED,'mono'))
    return c


def donut(data):
    c=Card('05-languages','Most used languages · bytes of owned non-fork repos',470,630,source=source_label(data))
    c.heading('04B','Languages, by bytes.','GITHUB / LANGUAGES')
    langs=data['languages'][:5]
    if len(data['languages'])>5:
        langs=langs+[{'name':'Other','bytes':sum(x['bytes'] for x in data['languages'][5:]),'color':MUTED}]
    if not langs:
        c.add(c.text(40,190,'No language bytes available.',22,MUTED)); return c
    total=sum(x['bytes'] for x in langs) or 1
    cx,cy,rx,ry=216,237,156,85
    start=-math.pi/2
    def pt(a,r=1,dy=0): return (cx+rx*r*math.cos(a),cy+ry*r*math.sin(a)+dy)
    segments=[]
    for i,lang in enumerate(langs):
        end=start+math.tau*lang['bytes']/total
        # Sampled walls follow the projected ellipse instead of a flat pie extrusion.
        angles=[start+(end-start)*k/40 for k in range(41)]
        walls=[]
        for a,b in zip(angles,angles[1:]):
            if math.sin((a+b)/2)>0:
                walls.append(poly([pt(a),pt(b),pt(b,dy=20),pt(a,dy=20)],lang['color'],opacity='.45'))
            else:
                walls.append(poly([pt(a,.57),pt(b,.57),pt(b,.57,20),pt(a,.57,20)],lang['color'],opacity='.3'))
        roof=poly([pt(a) for a in angles]+[pt(a,.57) for a in reversed(angles)],lang['color'],stroke=BG,stroke_width=2)
        segments.append(group(''.join(walls)+roof,style=f'--delay:{i*.1}s',**{'class':'lift' if i==0 else 'drop'}))
        start=end
    c.add(f'<ellipse cx="216" cy="270" rx="170" ry="83" fill="#000" opacity=".2"/>',''.join(segments),c.text(cx,cy+4,langs[0]['name'],21,INK,'800','middle'),c.text(cx,cy+25,f'{langs[0]["bytes"]/total:.0%} OF BYTES',10,MUTED,'mono','middle'))
    for i,lang in enumerate(langs):
        y=173+i*38
        c.add(circle(409,y-5,4,lang['color']),c.text(423,y,lang['name'],15,INK,'700'),c.text(590,y,f'{lang["bytes"]/total:.1%}',12,MUTED,'mono','end'))
    c.add(c.text(40,417,'Owned public repositories · forks excluded',14,INK),c.text(40,444,'Bytes reflect repository contents, not proficiency.',10,MUTED,'mono'))
    return c


def streaks(days):
    counts={date.fromisoformat(d['date']):d['count'] for d in days}
    end=max(counts,default=TODAY)
    run=[]; best=[]
    for day in sorted(counts):
        if counts[day]>0:
            if run and day-run[-1]!=timedelta(days=1): run=[]
            run.append(day)
            if len(run)>len(best): best=run[:]
        else: run=[]
    cursor=end if counts.get(end,0)>0 else end-timedelta(days=1)
    current=[]
    while counts.get(cursor,0)>0:
        current.append(cursor); cursor-=timedelta(days=1)
    return sorted(current),best


def date_range(days):
    return f'{days[0]:%d %b %Y} — {days[-1]:%d %b %Y}' if days else 'No active streak in this window'


def streak(data):
    c=Card('06-streak','Contribution streak · trailing-year window',340,source=source_label(data))
    c.heading('05','Consistency compounds.','CONTRIBUTION / STREAK')
    current,best=streaks(data['days'])
    c.add(path('M426 127V302M854 127V302',stroke=BORDER))
    for x,label,value,color in [(220,'TOTAL CONTRIBUTIONS',sum(d['count'] for d in data['days']),BUTTER),(640,'CURRENT STREAK',len(current),ORANGE),(1065,'LONGEST STREAK',len(best),SAGE)]:
        c.add(c.text(x,215,f'{value:,}',54,color,'800','middle'),c.text(x,248,label,12,MUTED,'mono','middle'))
    c.add(c.text(220,282,f'{data["days"][0]["date"]} — {data["days"][-1]["date"]}',11,MUTED,'mono','middle'),
          c.text(640,282,date_range(current),10,MUTED,'mono','middle'),c.text(1065,282,date_range(best),10,MUTED,'mono','middle'))
    c.add(circle(640,197,72,'none',stroke=BORDER,stroke_width=3),circle(640,197,72,'none',stroke=ORANGE,stroke_width=3,stroke_dasharray=f'{min(1,len(current)/30)*452:.1f} 452',transform='rotate(-90 640 197)',**{'class':'pulse'}),
          group(path('M628 146C610 124 631 118 632 99C643 111 640 119 648 125C657 113 666 134 654 146Q641 157 628 146Z',ORANGE)+path('M636 146Q629 137 642 126Q654 141 647 147Z',BUTTER),**{'class':'pulse'}))
    return c


def heat(count, peak):
    return HEAT[0] if count==0 else HEAT[min(5,max(1,math.ceil(math.log1p(count)/math.log1p(peak or 1)*5)))]


def tetris(data):
    c=Card('07-tetris','Contribution Tetris · real dates, column-by-column animation',420,source=source_label(data))
    c.heading('06','A year. One block at a time.','CONTRIBUTION / TETRIS')
    days={date.fromisoformat(d['date']):d['count'] for d in data['days']}
    end=max(days); start=end-timedelta(days=(end.weekday()+1)%7+52*7)
    peak=max(days.values(),default=0); busiest=max(days,key=days.get)
    x0,y0,step,size=96,188,21,16
    grid=[]; old_month=None
    for col in range(53):
        column_date=start+timedelta(days=col*7)
        month_day=min(end,column_date+timedelta(days=6))
        if month_day.month!=old_month:
            c.add(c.text(x0+col*step,174,month_day.strftime('%b'),11,MUTED,'mono'));old_month=month_day.month
        for row in range(7):
            day=column_date+timedelta(days=row)
            if day>end or day not in days:
                # Out-of-window cells are transparent, never fabricated contribution days.
                continue
            count=days[day]; x,y=x0+col*step,y0+row*step
            cell=rect(x,y,size,size,heat(count,peak),3,stroke=INK if day==TODAY else 'none',stroke_width=1.5,
                      **{'class':'pulse' if day==TODAY else 'day'})
            tip=f'{day.isoformat()} · {count} contributions'+(' · busiest day' if day==busiest else '')
            drop_at=.34+col*.16
            times=f'0;{drop_at/16:.5f};{(drop_at+.27)/16:.5f};{(drop_at+.36)/16:.5f};1'
            falling=group(cell+f'<animateTransform attributeName="transform" type="translate" values="0 -210;0 -210;0 5;0 0;0 0" keyTimes="{times}" dur="16s" repeatCount="indefinite"/>'+smil('opacity','0;0;1;1;1',16,keyTimes=times),transform='translate(0 0)')
            grid.append(group('<title>'+escape(tip)+'</title>'+falling,**{'class':'cell'}))
    c.add(''.join(grid))
    for row,label in [(1,'Mon'),(3,'Wed'),(5,'Fri')]: c.add(c.text(48,y0+row*step+12,label,11,MUTED,'mono'))
    # Rail, moving trolley, paying out cable and a block in the claw.
    c.add(path(f'M84 100H1220M84 106H1220',stroke='#3B3D3A',stroke_width=2))
    trolley=rect(-17,-5,34,14,BUTTER,3)+circle(-10,9,4,'#80672A')+circle(10,9,4,'#80672A')
    cable=path('M0 12V39',stroke=MUTED,stroke_width=1.5)+path('M-9 36V44L-4 49M9 36V44L4 49',stroke=BUTTER,stroke_width=2)+rect(-7,44,14,14,SAGE,2)
    crane_times=[0]+[(.25+i*.16)/16 for i in range(53)]+[.76,.96,1]
    crane_values=['96 100']+[f'{x0+i*step} 100' for i in range(53)]+['1188 100','96 100','96 100']
    cable_times=[0]; cable_values=['0 0']
    for col in range(53):
        for offset,extension in [(0,0),(.05,12),(.09,12),(.14,0)]:
            cable_times.append((.25+col*.16+offset)/16);cable_values.append(f'0 {extension}')
    cable_times.append(1);cable_values.append('0 0')
    moving_cable=group(cable+f'<animateTransform attributeName="transform" type="translate" values="{";".join(cable_values)}" keyTimes="{";".join(f"{v:.5f}" for v in cable_times)}" dur="16s" repeatCount="indefinite"/>')
    c.add(group(trolley+moving_cable+f'<animateTransform attributeName="transform" type="translate" values="{";".join(crane_values)}" keyTimes="{";".join(f"{v:.5f}" for v in crane_times)}" dur="16s" repeatCount="indefinite"/>',transform='translate(96 100)'))
    # A masked sweep lights only the calendar squares.
    mask=''.join(rect(x0+col*step,y0+row*step,size,size,'white',3) for col in range(53) for row in range(7) if start+timedelta(days=col*7+row) in days)
    c.defs.append('<mask id="grid-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="1280" height="420">'+mask+'</mask>')
    c.add(group(group(rect(-90,y0,90,146,'url(#shine)')+f'<animateTransform attributeName="transform" type="translate" values="0 0;1380 0;1380 0" keyTimes="0;.7;1" dur="16s" repeatCount="indefinite"/>'),mask='url(#grid-mask)',**{'class':'motion-only'}))
    c.add(c.text(96,371,f'PEAK / {days[busiest]} contributions · {busiest:%d %b %Y}',12,MUTED,'mono'),c.text(966,371,'Less',10,MUTED,'mono'))
    for i,color in enumerate(HEAT): c.add(rect(1007+i*24,357,16,16,color,3))
    c.add(c.text(1160,371,'More',10,MUTED,'mono'),c.text(96,399,'Today is outlined · hover a cell for its date and count',11,MUTED,'mono'))
    return c


def ribbon(data):
    c=Card('08-activity','Contribution activity · last 60 days as an extruded ribbon',450,source=source_label(data))
    c.heading('07','The shape of showing up.','ACTIVITY / 60 DAYS')
    days=data['days'][-60:]; peak=max((d['count'] for d in days),default=1) or 1
    x0,base,dx,depth,dy=72,345,18,30,-24
    for i in range(0,61,5):
        x=x0+i*dx; c.add(path(f'M{x} {base}l100 -80',stroke=BORDER))
    for i in range(5):
        c.add(path(f'M{x0+i*25} {base-i*20}h1080',stroke=BORDER))
    points=[(x0+i*dx,base-10-d['count']/peak*160) for i,d in enumerate(days)]
    front=poly([(x0,base)]+points+[(points[-1][0],base)],'url(#wall)',opacity='.9')
    roofs=[]
    for i,((x,y),(nx,ny)) in enumerate(zip(points,points[1:])):
        t=(days[i]['count']+days[i+1]['count'])/(2*peak)
        color='#'+''.join(f'{round(a+(b-a)*t):02x}' for a,b in zip((255,212,92),(255,138,61)))
        roofs.append(poly([(x,y),(x+depth,y+dy),(nx+depth,ny+dy),(nx,ny)],color,stroke=BG,stroke_width=.5))
    c.add(group(front+''.join(roofs),**{'class':'grow'}))
    ridge='M'+'L'.join(f'{x+depth/2:.2f} {y+dy/2:.2f}' for x,y in points)
    rider=circle(0,0,5,INK,stroke=ORANGE,stroke_width=3)+f'<animateMotion dur="12s" repeatCount="indefinite" path="{ridge}"/>'
    c.add(group(rider,**{'class':'motion-only'}))
    pi=max(range(len(days)),key=lambda i:days[i]['count'])
    px,py=points[pi]
    tx=min(1070,max(80,px-80)); ty=max(125,py-48)
    c.add(path(f'M{px+15} {py-15}L{tx+50} {ty+13}',stroke=BUTTER),rect(tx-8,ty-21,164,29,'#292318',8),c.text(tx+4,ty-2,f'PEAK / {peak} commits' .replace('commits','contribs'),11,BUTTER,'mono'))
    c.add(c.text(72,399,days[0]['date'],11,MUTED,'mono'),c.text(1210,399,days[-1]['date'],11,MUTED,'mono','end'),c.text(72,428,'Daily contribution counts · linear height · isometric projection',11,MUTED,'mono'))
    return c


def trophies(data):
    c=Card('09-trophies','Trophy cabinet · local milestone awards',440,source=source_label(data))
    c.heading('08','Milestones with a little weight.','TROPHY / CABINET')
    age=max(0,int((TODAY-date.fromisoformat(data['created'])).days/365.2425))
    metrics=[('Commits',data['commits'],[100,500,2000]),('Stars',data['stars'],[10,50,200]),('PRs',data['prs'],[5,25,100]),('Repos',data['repos'],[5,15,30]),('Followers',data['followers'],[5,25,100]),('Issues',data['issues'],[10,50,200]),('Years',age,[1,3,5])]
    for i,(label,val,thresholds) in enumerate(metrics):
        cx=119+i*174
        tier=sum(val>=t for t in thresholds)
        metal=['bronze','bronze','silver','gold'][tier]
        rank_name=['START','BRONZE','SILVER','GOLD'][tier]
        c.add(poly([(cx,126),(cx-70,277),(cx+70,277)],ACCENTS[i%4],opacity='.035'))
        c.add(poly([(cx-55,294),(cx+40,294),(cx+59,281),(cx-36,281)],'#3C3D39'),rect(cx-55,294,95,22,'#25272A'),poly([(cx+40,294),(cx+59,281),(cx+59,303),(cx+40,316)],'#16181B'))
        cup=path(f'M{cx-27} 174H{cx+27}V197Q{cx+27} 224 {cx+6} 228V251H{cx+23}V260H{cx-23}V251H{cx-6}V228Q{cx-27} 224 {cx-27} 197Z',f'url(#{metal})',stroke='#EEE7DD',stroke_opacity='.3')
        handles=path(f'M{cx-27} 182H{cx-42}Q{cx-44} 214 {cx-23} 213M{cx+27} 182H{cx+42}Q{cx+44} 214 {cx+23} 213',stroke=f'url(#{metal})',stroke_width=6)
        c.defs.append(f'<linearGradient id="turn{i}"><stop stop-color="#FFFFFF" stop-opacity="0"/><stop offset=".5" stop-color="#FFFFFF" stop-opacity=".3"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></linearGradient><clipPath id="cup{i}">'+rect(cx-24,177,48,41,'white',12)+'</clipPath>')
        engraving=c.text(cx,202,rank_name,9,'#4C382B','mono','middle')
        c.add(group(handles+cup+group(rect(cx-24,177,48,41,f'url(#turn{i})',12,**{'class':'turntable'}),clip_path=f'url(#cup{i})')+engraving,style=f'animation-delay:{i*.27}s',**{'class':'float'}),c.text(cx,345,label,17,INK,'700','middle'),c.text(cx,371,f'{val:,} / {thresholds[min(tier,2)]:,}',11,MUTED,'mono','middle'))
        c.add(rect(cx-55,389,110,5,BORDER,3),rect(cx-55,389,min(110,110*val/thresholds[min(tier,2)]),5,ACCENTS[i%4],3))
    c.add(c.text(40,425,'LOCAL MILESTONES / commits use the last 12 months; years use account age.',10,MUTED,'mono'))
    return c


def achievements(data):
    c=Card('10-achievements','GitHub achievements · original illustrated glyphs',360,source='LIVE GITHUB ACHIEVEMENTS' if data['source']=='live' else 'SAMPLE BADGES · SCRAPE UNAVAILABLE')
    c.heading('09','Little badges. Real curiosity.','GITHUB / ACHIEVEMENTS')
    badges=data['badges']
    # No official badge artwork is copied; these are original line glyphs.
    for i,badge in enumerate(badges[:7]):
        cx=100+(1080/max(1,len(badges[:7])-1))*i if len(badges)>1 else 640
        cy=206
        pts=[(cx+57*math.cos(math.pi/6+k*math.tau/6),cy+57*math.sin(math.pi/6+k*math.tau/6)) for k in range(6)]
        color=ACCENTS[i%4]
        shape=poly(pts,'#1A1C1F',stroke=color,stroke_width=2)+poly([(cx+(x-cx)*.82,cy+(y-cy)*.82) for x,y in pts],'none',stroke=color,stroke_opacity='.2')
        glyphs=[path(f'M{cx-22} {cy+15}Q{cx-9} {cy-25} {cx+18} {cy-18}L{cx+26} {cy-2}L{cx+8} {cy+5}L{cx-4} {cy+22}Z',stroke=color,stroke_width=3),
                path(f'M{cx+5} {cy-27}L{cx-17} {cy+4}H{cx-2}L{cx-7} {cy+27}L{cx+21} {cy-7}H{cx+3}Z',color),
                circle(cx,cy,22,'none',stroke=color,stroke_width=3)+path(f'M{cx-10} {cy}l8 9 17-21',stroke=color,stroke_width=3),
                path(f'M{cx-23} {cy-15}l-12 15 12 15M{cx+23} {cy-15}l12 15-12 15M{cx+7} {cy-22}l-14 44',stroke=color,stroke_width=3),
                poly([(cx+math.cos(-math.pi/2+k*math.pi/5)*(27 if k%2==0 else 12),cy+math.sin(-math.pi/2+k*math.pi/5)*(27 if k%2==0 else 12)) for k in range(10)],color),
                path(f'M{cx-20} {cy+17}V{cy-8}Q{cx-20} {cy-27} {cx} {cy-21}Q{cx+20} {cy-27} {cx+20} {cy-8}V{cy+17}Z',stroke=color,stroke_width=3)+path(f'M{cx} {cy-18}V{cy+18}M{cx-15} {cy}H{cx+15}',stroke=color,stroke_width=2)]
        c.add(group(group(shape+glyphs[i%len(glyphs)],**{'class':'flip'}),style=f'--delay:{i*.3}s',**{'class':'badge'}))
        if badge['tier']>1:
            c.add(rect(cx+25,cy-50,36,23,color,8),c.text(cx+43,cy-34,f'x{badge["tier"]}',11,BG,'mono','middle'))
        for j,line in enumerate(wrap(badge['name'],153,15,'700',2)):
            c.add(c.text(cx,292+j*20,line,15,INK,'700','middle'))
    c.add(c.text(40,340,'Original glyphs / badge names and tiers follow the public profile when available.',10,MUTED,'mono'))
    return c


def project(index,repo,color):
    c=Card(f'12-project-{index}',repo['name'],300,630,color)
    name=repo['name']; lang=repo.get('primaryLanguage') or {'name':repo.get('language') or 'Source'}
    size=min(31,430/width(name,1,'800'))
    c.add(logo('github',33,31,24,color=BG),rect(514,31,80,25,'none',12,stroke=BG,stroke_opacity='.3'),c.text(554,48,'Public',11,BG,'mono','middle'),
          c.text(33,105,name,size,BG,'800'))
    desc=repo.get('description') or f'A public {lang["name"]} repository. Explore the code on GitHub.'
    for j,line in enumerate(wrap(desc,550,19,'500',2)):
        c.add(c.text(33,153+j*27,line,19,'#302A25'))
    pill=width(lang['name'],12,'mono')+32
    c.add(rect(33,222,pill,29,BG,14,opacity='.1'),c.text(49,242,lang['name'],12,BG,'mono'))
    mapping={'Python':'python','JavaScript':'javascript','TypeScript':'typescript','Dart':'dart','PHP':'php','HTML':'html5','CSS':'css3'}
    techs=repo.get('tech') or [mapping.get(lang['name'],'github')]
    for j,slug in enumerate(techs[:5]):
        c.add(rect(33+pill+12+j*39,222,30,29,BG,8,opacity='.08'),logo(slug,40+pill+12+j*39,229,16,color=BG))
    c.add(c.text(592,271,'VIEW SOURCE >',11,BG,'mono','end'),rect(-100,0,100,300,'url(#shine)',**{'class':'shine motion-only'}))
    return c


def button(index,slug,label):
    c=Card(f'13-link-{index}',label,84,172)
    c.add(logo(slug,18,26,25,color=INK),c.text(53,44,label,11,INK,'mono'),
          path('M18 65H154',stroke=ORANGE,stroke_width=2,filter='url(#glow)',**{'class':'pulse'}))
    return c


def footer():
    c=Card('14-footer','Thanks for stopping by — let’s build something that scales.',120)
    message="Thanks for stopping by — let's build something that scales."
    c.defs.append('<clipPath id="footer-window">'+rect(0,-24,1100,34,'white',**{'class':'footer-type'})+'</clipPath>')
    c.add(c.text(40,68,'$',21,ORANGE,'mono'),group(group(c.text(0,0,message,20,INK,'mono'),**{'class':'footer-type'}),transform='translate(73 68)'),rect(73+width(message,20,'mono')+8,49,11,24,ORANGE,**{'class':'cursor'}))
    return c


def write_readme(data, awards=None):
    def img(file,alt,w='100%'):
        return f'<img src="./profile/cards/{file}.svg" width="{w}" alt="{escape(alt,quote=True)}" />'
    stats_alt = 'GitHub stats · log-scaled isometric bars' if data.get('source') != 'sample' else 'GitHub stats · sample values are explicitly labelled'
    awards_alt = 'GitHub achievements · original illustrated glyphs' if (awards and awards.get('source') == 'live') else 'GitHub achievements; sample badges are labelled'
    lines=['<!-- Generated by profile/render.py. Edit profile/config.json, then render. -->','<div align="center">','',img('01-header',f'{CFG["name"]} · {CFG["role"]}'),'',
           f'<img src="https://komarev.com/ghpvc/?username={USER}&amp;color=FF8A3D&amp;style=flat-square&amp;label=PROFILE+VIEWS" alt="Profile views" />','',img('02-about','About me, presented as a chat conversation'),'',img('03-tech','36 tools across three animated rings'),'',
           img('04-stats',stats_alt,'49%'),img('05-languages','Most used languages by repository bytes','49%'),'']
    for name,alt in [('06-streak','Contribution totals and current and longest streaks'),('07-tetris','Contribution Tetris calendar'),('08-activity','Daily contribution activity for the last 60 days'),('09-trophies','Local milestone trophy cabinet'),('10-achievements',awards_alt)]:
        lines.extend([img(name,alt),''])
    for i,repo in enumerate(data['projects'][:4],1):
        url=repo.get('url') or f'https://github.com/{USER}/{repo["name"]}'
        lines.append(f'<a href="{escape(url,quote=True)}">{img(f"12-project-{i}",repo["name"],"49%")}</a>')
        if i%2==0: lines.append('')
    for i,link in enumerate(CFG['links'],1):
        lines.append(f'<a href="{escape(link["url"],quote=True)}">{img(f"13-link-{i}",link["label"],"13.4%")}</a>')
    lines+=['',img('14-footer','Thanks for stopping by — let’s build something that scales.'),'','</div>','',
            '<!-- Card SVGs contain embedded subset WOFF fonts and no JavaScript. -->','']
    readme='\n'.join(lines)
    if os.getenv('PROFILE_OUTPUT'):
        (OUT/'README.md').write_text(readme,encoding='utf-8')
    else:
        (ROOT/'README.md').write_text(readme,encoding='utf-8')
        preview=readme.replace('./profile/cards/','./cards/')
        (HERE/'preview.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M Ahmar · animated GitHub profile</title><style>body{margin:24px auto;padding:0 12px;max-width:1280px;background:#070809;color:#F3EEE6}img{height:auto;vertical-align:top;margin-bottom:14px}a{color:inherit}a:focus-visible{outline:3px solid #FF8A3D;outline-offset:4px}</style><body>'+preview+'</body></html>',encoding='utf-8')


def main():
    global fetch_avatar_cached
    OUT.mkdir(parents=True,exist_ok=True)
    data=fetch_data()
    awards=fetch_achievements()
    fetch_avatar_cached=fetch_avatar()
    cards=[header(data,fetch_avatar_cached),about(),tech(),stats(data),donut(data),streak(data),tetris(data),ribbon(data),trophies(data),achievements(awards)]
    cards += [project(i,r,ACCENTS[i-1]) for i,r in enumerate(data['projects'][:4],1)]
    cards += [button(i,l['icon'],l['label']) for i,l in enumerate(CFG['links'],1)]
    cards += [footer()]
    manifest=[c.save() for c in cards]
    (OUT/'data.json').write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    (OUT/'achievements.json').write_text(json.dumps(awards,indent=2)+'\n',encoding='utf-8')
    (OUT/'manifest.json').write_text(json.dumps({'static':STATIC,'cards':manifest},indent=2)+'\n',encoding='utf-8')
    write_readme(data, awards)
    print(f'Rendered {len(cards)} cards into {OUT}. Data: {data["source"]}. Static: {STATIC}.')


if __name__=='__main__':
    main()
