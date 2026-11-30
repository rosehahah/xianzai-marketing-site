#!/usr/bin/env python3
"""Build the bilingual static marketing site and render its Markdown policies."""
from pathlib import Path
import html
import hashlib
import json
import os
import re
import shutil
import struct

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'dist'
BASE_PATH = os.environ.get('SITE_BASE_PATH', '').strip('/')
BASE_PREFIX = f'/{BASE_PATH}' if BASE_PATH else ''
SITE_URL = os.environ.get('SITE_URL', '').rstrip('/')
SITE_URL_TOKEN = '{{SITE_URL}}'
ROBOTS_OVERRIDE = os.environ.get('SITE_ROBOTS', '').strip()
APP_STORE_URL = 'https://apps.apple.com/cn/app/%E8%8B%8B%E5%9C%A8/id6814311061'
# Verified against the approved xiannow.top website record on 2026-11-20.
ICP_REGISTRATION = '<div class="footer-registration"><a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer" lang="zh-CN">京ICP备2025150389号-2</a></div>'


def with_base_path(value: str) -> str:
    """Prefix root-relative URLs for hosts such as GitHub project Pages."""
    if not BASE_PREFIX:
        return value
    return re.sub(r'(["\'(])/(?![/>])', lambda match: match.group(1) + BASE_PREFIX + '/', value)


def public_url(path: str) -> str:
    """Return an absolute production URL, or a root-relative local fallback."""
    normalized = '/' + path.lstrip('/')
    return f'{SITE_URL}{normalized}' if SITE_URL else normalized


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = content.replace(SITE_URL_TOKEN, SITE_URL)
    if ROBOTS_OVERRIDE:
        if not re.fullmatch(r'[A-Za-z0-9,:._ -]+', ROBOTS_OVERRIDE):
            raise ValueError('SITE_ROBOTS contains unsupported characters')
        rendered = re.sub(
            r'(<meta\s+name="robots"\s+content=")[^"]*(")',
            lambda match: match.group(1) + ROBOTS_OVERRIDE + match.group(2),
            rendered,
            flags=re.IGNORECASE,
        )
    path.write_text(with_base_path(rendered), encoding='utf-8')


def write_route(route: str, content: str) -> None:
    write_text(DIST / route / 'index.html', content)


if DIST.exists():
    shutil.rmtree(DIST)
DIST.mkdir(parents=True)

for name in ('site.css', 'site.js', 'event-photo.css', 'favicon.png'):
    source = ROOT / name
    target = DIST / name
    if source.suffix in ('.css', '.js', '.svg'):
        write_text(target, source.read_text(encoding='utf-8'))
    else:
        shutil.copy2(source, target)

def ignored_asset_sources(directory: str, names: list[str]) -> set[str]:
    """Keep archival PNG sources in Git without shipping duplicates to production."""
    ignored = {name for name in names if name == '.DS_Store'}
    if Path(directory).name in {'templates', 'scenes'}:
        ignored.update(name for name in names if name.endswith('.png'))
    return ignored


def verify_gallery_derivatives() -> None:
    """Fail the build when a PNG mother asset and its WebP drift apart."""
    manifest_path = ROOT / 'assets' / 'gallery-webp-manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    records = manifest.get('assets')
    if not isinstance(records, list):
        raise ValueError('gallery WebP manifest must contain an assets list')
    expected_sources = {
        path.relative_to(ROOT).as_posix()
        for folder in ('templates', 'scenes')
        for path in (ROOT / 'assets' / folder).glob('*.png')
    }
    if not all(isinstance(record, dict) for record in records):
        raise ValueError('gallery WebP manifest assets must be objects')
    listed_sources = {record.get('source') for record in records}
    if listed_sources != expected_sources:
        raise ValueError('gallery WebP manifest source list is stale; regenerate gallery images')
    for record in records:
        for key, digest_key in (('source', 'source_sha256'), ('output', 'output_sha256')):
            relative = record.get(key)
            expected_digest = record.get(digest_key)
            if not isinstance(relative, str) or not isinstance(expected_digest, str):
                raise ValueError(f'invalid gallery WebP manifest record: {record!r}')
            path = (ROOT / relative).resolve()
            try:
                path.relative_to(ROOT.resolve())
            except ValueError as exc:
                raise ValueError(f'gallery manifest path escapes the repository: {relative}') from exc
            if not path.is_file():
                raise ValueError(f'missing gallery asset: {relative}')
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != expected_digest:
                raise ValueError(f'stale gallery derivative metadata for {relative}; regenerate gallery images')


verify_gallery_derivatives()
shutil.copytree(ROOT / 'assets', DIST / 'assets', ignore=ignored_asset_sources)
if BASE_PREFIX:
    # Gallery manifests contain root-relative image paths.
    for manifest_name in ('templates.json', 'templates.en.json'):
        manifest = DIST / 'assets' / manifest_name
        manifest.write_text(with_base_path(manifest.read_text(encoding='utf-8')), encoding='utf-8')

def image_dimensions(image_path: str) -> tuple[int, int]:
    """Read dimensions from the retained PNG source without a build dependency."""
    source = ROOT / image_path.lstrip('/')
    if source.suffix.lower() == '.webp':
        source = source.with_suffix('.png')
    with source.open('rb') as handle:
        header = handle.read(24)
    if len(header) != 24 or header[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError(f'Expected PNG gallery image: {source}')
    return struct.unpack('>II', header[16:24])


def gallery_cards(locale: str) -> str:
    english = locale == 'en'
    manifest_name = 'templates.en.json' if english else 'templates.json'
    items = json.loads((ROOT / 'assets' / manifest_name).read_text(encoding='utf-8'))
    chinese_categories = {'日常': 'daily', '心情': 'mood', '档案': 'profile', '故事': 'story'}
    category_labels = ({
        'daily': 'Playful days', 'mood': 'People & moods',
        'profile': 'Character cards', 'story': 'Cinematic stories',
    } if english else {
        'daily': '奇趣日常', 'mood': '心情关系',
        'profile': '角色档案', 'story': '电影叙事',
    })
    cards = []
    for index, item in enumerate(items):
        category = item['category'] if english else chinese_categories[item['category']]
        name = html.escape(item['name'])
        description = html.escape(item['description'])
        image = html.escape(item['image'], quote=True)
        width, height = image_dimensions(item['image'])
        label = (f'View the {item["name"]} frame in XianNow' if english
                 else f'在苋在中查看{item["name"]}片方')
        alt = (f'{item["name"]} frame example. {item["description"]}' if english
               else f'{item["name"]}片方视觉示例，{item["description"]}')
        cards.append(f'''<article class="frame-card" data-category="{category}" style="animation-delay:{min(index * 35, 280)}ms">
<a href="{APP_STORE_URL}" target="_blank" rel="noreferrer" aria-label="{html.escape(label, quote=True)}">
<div class="frame-card-image"><img data-src="{image}" alt="{html.escape(alt, quote=True)}" width="{width}" height="{height}" loading="lazy" decoding="async"><noscript class="lazy-image-fallback"><img src="{image}" alt="{html.escape(alt, quote=True)}" width="{width}" height="{height}" loading="lazy" decoding="async"></noscript><span class="card-category">{category_labels[category]}</span></div>
<div class="frame-meta"><div><h3>{name}</h3><p>{description}</p></div><span class="card-arrow" aria-hidden="true">↗</span></div>
</a></article>''')
    return '\n'.join(cards)


def add_intrinsic_dimensions(content: str) -> str:
    """Add stable layout dimensions to retained source images used in the page."""
    def annotate(match: re.Match) -> str:
        tag = match.group(0)
        if re.search(r'\bwidth="\d+"', tag) and re.search(r'\bheight="\d+"', tag):
            return tag
        source_match = re.search(r'\b(?:data-src|src)="([^"?]+)', tag)
        if not source_match:
            return tag
        source = source_match.group(1)
        if not source.startswith(('/assets/templates/', '/assets/scenes/')):
            return tag
        width, height = image_dimensions(source)
        return tag.replace('<img ', f'<img width="{width}" height="{height}" ', 1)

    return re.sub(r'<img\b[^>]*>', annotate, content)


def render_home(source_name: str, locale: str) -> str:
    source = (ROOT / source_name).read_text(encoding='utf-8')
    marker = '<!-- FRAME_GRID -->'
    if marker not in source:
        raise ValueError(f'Missing gallery build marker in {source_name}')
    return add_intrinsic_dimensions(source.replace(marker, gallery_cards(locale)))


zh_home = render_home('index.html', 'zh')
en_home = render_home('index.en.html', 'en')
write_route('zh', zh_home)
write_route('en', en_home)


def root_language_page() -> str:
    description = 'Choose Chinese or English to explore XianNow, a creative iPhone camera app with live-preview frames and mood presets.'
    canonical = public_url('/')
    zh_url = public_url('/zh/')
    en_url = public_url('/en/')
    image_url = public_url('/assets/video/hero-en-poster.jpg')
    return f'''<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#f8f7f3"><meta name="robots" content="index,follow,max-image-preview:large">
<meta name="description" content="{description}"><meta name="referrer" content="strict-origin-when-cross-origin">
<title>XianNow / 苋在 | Creative iPhone Camera App</title>
<link rel="canonical" href="{canonical}"><link rel="alternate" hreflang="zh-CN" href="{zh_url}"><link rel="alternate" hreflang="en" href="{en_url}"><link rel="alternate" hreflang="x-default" href="{canonical}">
<link rel="icon" type="image/png" href="/favicon.png"><link rel="apple-touch-icon" href="/assets/app-icon.png"><link rel="stylesheet" href="/site.css?v=20261128-seo">
<meta property="og:type" content="website"><meta property="og:site_name" content="XianNow / 苋在"><meta property="og:title" content="XianNow / 苋在 | Creative iPhone Camera App"><meta property="og:description" content="{description}"><meta property="og:url" content="{canonical}"><meta property="og:image" content="{image_url}"><meta property="og:image:alt" content="XianNow creative camera frames, moods, and characters">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="XianNow / 苋在 | Creative iPhone Camera App"><meta name="twitter:description" content="Choose a language to explore XianNow."><meta name="twitter:image" content="{image_url}">
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"WebSite","@id":"{canonical}#website","url":"{canonical}","name":"XianNow / 苋在","inLanguage":["zh-CN","en"]}}</script>
<script>
(function () {{
  var saved = null;
  try {{ saved = window.localStorage.getItem('xiannow-language'); }} catch (_) {{}}
  var language = saved === 'zh' || saved === 'en' ? saved : (navigator.language || '').toLowerCase().startsWith('zh') ? 'zh' : 'en';
  var target = new URL(language.concat(String.fromCharCode(47)), window.location.href);
  target.search = window.location.search;
  target.hash = window.location.hash;
  window.location.replace(target.href);
}}());
</script></head><body class="language-page">
<main class="language-card"><img src="/assets/app-icon.png" alt="" width="76" height="76"><p class="legal-kicker">XIANNow / 苋在</p><h1>Choose your language<br><span>选择语言</span></h1><div class="language-actions"><a class="button button-dark" href="/en/" hreflang="en">English</a><a class="button button-pink" href="/zh/" hreflang="zh-CN">中文</a></div></main>
<footer class="language-footer">{ICP_REGISTRATION}</footer>
</body></html>'''


write_text(DIST / 'index.html', root_language_page())

renderer = MarkdownIt('default', {'html': False, 'linkify': False}).enable('table')

LEGAL_LOCALES = {
    'zh': {
        'lang': 'zh-CN',
        'brand': '苋在',
        'home_label': '苋在首页',
        'back': '← 返回苋在',
        'nav_label': '法律页面',
        'terms': '用户协议',
        'privacy': '隐私政策',
        'description': {
            'terms': '阅读苋在 iPhone 摄影 App 的用户协议，了解服务内容、胶卷购买、知识产权、使用规范与联系渠道。',
            'privacy': '阅读苋在隐私政策，了解照片、设备权限、天气、统计信息和本地创作数据如何处理。',
        },
        'tagline': '把日常拍成自己的故事。',
        'support': '客服与反馈',
        'back_home': '返回首页',
        'version': '当前版本',
        'switch_label': 'Switch to English',
        'switch_text': 'EN',
        'other_locale': 'en',
        'source_terms': '用户协议.md',
        'source_privacy': '隐私政策.md',
    },
    'en': {
        'lang': 'en',
        'brand': 'XianNow',
        'home_label': 'XianNow home',
        'back': '← Back to XianNow',
        'nav_label': 'Legal pages',
        'terms': 'Terms of Use',
        'privacy': 'Privacy Policy',
        'description': {
            'terms': 'Read the XianNow Terms of Use for service rules, purchases, intellectual property, acceptable use, and support.',
            'privacy': 'Read the XianNow Privacy Policy for details about photos, device permissions, weather, analytics, and on-device creative data.',
        },
        'tagline': 'Turn everyday moments into stories of your own.',
        'support': 'Support & feedback',
        'back_home': 'Back to home',
        'version': 'Current page',
        'switch_label': '切换到中文',
        'switch_text': '中文',
        'other_locale': 'zh',
        'source_terms': 'terms.en.md',
        'source_privacy': 'privacy.en.md',
    },
}


def legal_page(locale: str, slug: str, markdown: str) -> str:
    copy = LEGAL_LOCALES[locale]
    other_locale = copy['other_locale']
    title = copy[slug]
    article = renderer.render(markdown)
    article = re.sub(r'^<h1>.*?</h1>\s*', '', article, count=1, flags=re.DOTALL)
    description = copy['description'][slug]
    canonical = public_url(f'/{locale}/{slug}/')
    zh_url = public_url(f'/zh/{slug}/')
    en_url = public_url(f'/en/{slug}/')
    image_url = public_url('/assets/app-icon.png')
    og_locale = 'en_US' if locale == 'en' else 'zh_CN'
    return f'''<!doctype html>
<html lang="{copy['lang']}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="content-language" content="{copy['lang']}"><meta name="theme-color" content="#f4f5f8"><meta name="robots" content="index,follow,max-image-preview:large">
<meta name="description" content="{description}"><meta name="referrer" content="strict-origin-when-cross-origin">
<title>{title} | {copy['brand']}</title>
<link rel="canonical" href="{canonical}"><link rel="alternate" hreflang="zh-CN" href="{zh_url}"><link rel="alternate" hreflang="en" href="{en_url}"><link rel="alternate" hreflang="x-default" href="{zh_url}">
<link rel="icon" type="image/png" href="/favicon.png"><link rel="apple-touch-icon" href="/assets/app-icon.png"><link rel="stylesheet" href="/site.css?v=20261128-seo">
<meta property="og:type" content="article"><meta property="og:site_name" content="XianNow / 苋在"><meta property="og:locale" content="{og_locale}"><meta property="og:title" content="{title} | {copy['brand']}"><meta property="og:description" content="{description}"><meta property="og:url" content="{canonical}"><meta property="og:image" content="{image_url}"><meta property="og:image:alt" content="XianNow / 苋在 App icon">
<meta name="twitter:card" content="summary"><meta name="twitter:title" content="{title} | {copy['brand']}"><meta name="twitter:description" content="{description}"><meta name="twitter:image" content="{image_url}">
</head><body class="legal-page">
<header class="legal-top"><a class="legal-back" href="/{locale}/">{copy['back']}</a><a class="brand" href="/{locale}/" aria-label="{copy['home_label']}"><img src="/assets/app-icon.png" alt="" width="40" height="40"><span>{copy['brand']}</span></a><nav class="legal-top-links" aria-label="{copy['nav_label']}"><a href="/{locale}/terms/">{copy['terms']}</a><a href="/{locale}/privacy/">{copy['privacy']}</a><a class="language-link" href="/{other_locale}/{slug}/" hreflang="{LEGAL_LOCALES[other_locale]['lang']}" aria-label="{copy['switch_label']}">{copy['switch_text']}</a></nav></header>
<main class="legal-main"><p class="legal-kicker">XIÁNZÀI / LEGAL</p><h1>{title}</h1><article class="legal-content">{article}</article></main>
<footer class="site-footer legal-footer"><div class="footer-brand"><a class="brand" href="/{locale}/"><img src="/assets/app-icon.png" alt="" width="38" height="38"><span>{copy['brand']}</span></a><p>{copy['tagline']}</p></div><nav class="footer-links" aria-label="{copy['nav_label']}"><a href="/{locale}/terms/">{copy['terms']}</a><a href="/{locale}/privacy/">{copy['privacy']}</a><a href="/{locale}/#faq">{copy['support']}</a><a href="/{locale}/">{copy['back_home']}</a></nav><div class="footer-bottom"><span>© 2026 {copy['brand']}</span><span>{copy['version']} · {title}</span></div>{ICP_REGISTRATION}</footer>
<script>document.querySelectorAll('.language-link').forEach(function (link) {{ link.addEventListener('click', function () {{ try {{ window.localStorage.setItem('xiannow-language', '{other_locale}'); }} catch (_) {{}} }}); }});</script>
</body></html>'''


rendered_legal = {}
for locale, copy in LEGAL_LOCALES.items():
    for slug in ('terms', 'privacy'):
        source_name = copy[f'source_{slug}']
        markdown = (ROOT / 'content' / source_name).read_text(encoding='utf-8')
        page = legal_page(locale, slug, markdown)
        rendered_legal[(locale, slug)] = page
        write_route(f'{locale}/{slug}', page)
        write_text(DIST / locale / f'{slug}.html', page)

# Keep the original Chinese legal URLs stable for existing in-App and external links.
for slug in ('terms', 'privacy'):
    page = rendered_legal[('zh', slug)]
    write_route(slug, page)
    write_text(DIST / f'{slug}.html', page)


def event_photo_page(kind: str, markdown: str, locale: str = 'zh') -> str:
    """Independent product pages: no homepage scripts, cookies, or external assets."""
    is_privacy = kind == 'privacy'
    english = locale == 'en'
    product_home = '/event-photo/en/' if english else '/event-photo/'
    privacy_route = product_home + 'privacy/'
    title = ('Privacy Policy' if is_privacy else 'Support & Help') if english else ('隐私政策' if is_privacy else '支持与帮助')
    route = privacy_route if is_privacy else product_home
    other_home = '/event-photo/' if english else '/event-photo/en/'
    other_route = other_home + ('privacy/' if is_privacy else '')
    canonical = public_url(route)
    zh_route = '/event-photo/privacy/' if is_privacy else '/event-photo/'
    en_route = '/event-photo/en/privacy/' if is_privacy else '/event-photo/en/'
    zh_url = public_url(zh_route)
    en_url = public_url(en_route)
    description = ('现场活动拍摄如何处理本地照片、系统权限、模板素材、免费首场资格和 Apple 购买。'
                   if is_privacy else '现场活动拍摄的拍摄保存、免费首场、Pro 购买与恢复帮助，以及官方联系渠道。')
    if english:
        description = ('How 现场活动拍摄 handles local photos, permissions, template downloads, free-event allowance and Apple purchases.'
                       if is_privacy else 'Camera, saving, free-event allowance, Pro purchase and restore help for 现场活动拍摄.')
    article = renderer.render(markdown)
    section_number = 0
    headings = []

    def anchor_heading(match):
        nonlocal section_number
        section_number += 1
        anchor = f'section-{section_number}'
        headings.append((anchor, match.group(1)))
        return f'<h2 id="{anchor}">{match.group(1)}</h2>'

    article = re.sub(r'<h2>(.*?)</h2>', anchor_heading, article)
    contents = ''.join(f'<li><a href="#{anchor}">{heading}</a></li>' for anchor, heading in headings)
    lede = ('普通拍摄在设备上处理；联网素材、Apple 购买和管理员模板发布分别说明。'
            if is_privacy else '活动前设好文字、Logo 和色调，现场直接拍出统一成片。拍摄、保存和购买的问题，从这里开始。')
    if english:
        lede = ('Ordinary captures are processed on your device. Downloads, Apple purchases and authorized template publishing are explained separately.'
                if is_privacy else 'Set your event text, logo and color style before shooting. Find help with capturing, saving and Pro here. The app interface is currently in Simplified Chinese.')
    quick_start = '' if is_privacy else '''<section class="event-start" aria-labelledby="start-title">
<div><span class="event-number">01—03</span><h2 id="start-title">从一场活动开始</h2></div>
<ol><li><strong>创建活动</strong><span>选择活动场景，挑好模板。</span></li><li><strong>设好风格</strong><span>改文字、Logo 和滤镜强度。</span></li><li><strong>现场拍摄</strong><span>先拍出第一张，再继续记录。</span></li></ol>
<p class="event-scenes">茶咖相聚 <span>·</span> 灵感工坊 <span>·</span> 生活市集 <span>·</span> 分享沙龙 <span>·</span> 户外同行</p>
</section>'''
    if english and not is_privacy:
        quick_start = '''<section class="event-start" aria-labelledby="start-title">
<div><span class="event-number">01—03</span><h2 id="start-title">Start with one event</h2></div>
<ol><li><strong>Create an event</strong><span>Choose a scene and a template.</span></li><li><strong>Set your style</strong><span>Edit text, logo and filter intensity.</span></li><li><strong>Capture the event</strong><span>Save your first photo, then keep shooting.</span></li></ol>
<p class="event-scenes">Tea &amp; coffee <span>·</span> Creative workshops <span>·</span> Lifestyle markets <span>·</span> Sharing salons <span>·</span> Outdoor gatherings</p>
</section>'''
    support_label = 'Support' if english else '支持帮助'
    privacy_label = 'Privacy' if english else '隐私政策'
    lang = 'en' if english else 'zh-CN'
    other_lang = 'zh-CN' if english else 'en'
    contact_text = 'Need more help?' if english else '需要进一步帮助？'
    contact_copy = 'Developer / operator: 韩月 (Han Yue)<br>Email us for product support or privacy requests.' if english else '开发者 / 运营者：韩月<br>产品支持与隐私请求均可通过邮件联系。'
    image_url = public_url('/assets/app-icon.png')
    og_locale = 'en_US' if english else 'zh_CN'
    page_title = f'{title} | 现场活动拍摄'
    return f'''<!doctype html>
<html lang="{lang}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="content-language" content="{lang}"><meta name="theme-color" content="#f8f7f3"><meta name="robots" content="index,follow,max-image-preview:large">
<meta name="description" content="{description}"><meta name="referrer" content="strict-origin-when-cross-origin">
<title>{page_title}</title><link rel="canonical" href="{canonical}">
<link rel="alternate" hreflang="zh-CN" href="{zh_url}"><link rel="alternate" hreflang="en" href="{en_url}"><link rel="alternate" hreflang="x-default" href="{zh_url}">
<link rel="icon" type="image/png" href="/favicon.png"><link rel="apple-touch-icon" href="/assets/app-icon.png"><link rel="stylesheet" href="/event-photo.css">
<meta property="og:type" content="article"><meta property="og:site_name" content="现场活动拍摄"><meta property="og:locale" content="{og_locale}"><meta property="og:title" content="{page_title}"><meta property="og:description" content="{description}"><meta property="og:url" content="{canonical}"><meta property="og:image" content="{image_url}"><meta property="og:image:alt" content="现场活动拍摄 App icon">
<meta name="twitter:card" content="summary"><meta name="twitter:title" content="{page_title}"><meta name="twitter:description" content="{description}"><meta name="twitter:image" content="{image_url}">
</head><body class="event-page">
<a class="event-skip" href="#main">{'Skip to content' if english else '跳到正文'}</a>
<header class="event-header"><a class="event-brand" href="{product_home}"><span class="event-mark" aria-hidden="true"></span><span>现场活动拍摄</span></a><nav aria-label="{'Product information' if english else '产品信息'}"><a href="{product_home}"{' aria-current="page"' if not is_privacy else ''}>{support_label}</a><a href="{privacy_route}"{' aria-current="page"' if is_privacy else ''}>{privacy_label}</a><a href="{other_route}" lang="{other_lang}" hreflang="{other_lang}">{'中文' if english else 'English'}</a></nav></header>
<main id="main" class="event-main"><section class="event-intro"><p class="event-kicker">{'PRIVACY' if is_privacy else 'SUPPORT'} / 现场活动拍摄</p><h1>{title}<span class="event-title-square" aria-hidden="true"></span></h1><p class="event-lede">{lede}</p><p class="event-updated">{'Updated: October 16, 2026' if english else '更新日期：2026 年 10 月 16 日'}</p></section>
{quick_start}
<div class="event-reading"><aside class="event-toc"><h2>{'On this page' if english else '本页内容'}</h2><ol>{contents}</ol></aside><article class="event-content" aria-label="{title}">{article}</article></div>
<section class="event-contact" aria-labelledby="contact-title"><div><p class="event-kicker">CONTACT</p><h2 id="contact-title">{contact_text}</h2><p>{contact_copy}</p></div><a href="mailto:hanr6969@gmail.com">hanr6969@gmail.com <span aria-hidden="true">↗</span></a></section>
</main>
<footer class="event-footer"><span>© 2026 韩月 · 现场活动拍摄</span><nav aria-label="{'Footer' if english else '页脚'}"><a href="{product_home}">{support_label}</a><a href="{privacy_route}">{privacy_label}</a><a href="https://www.apple.com/legal/internet-services/itunes/dev/stdeula/">{'Apple Standard EULA' if english else 'Apple 标准使用条款'}</a></nav></footer>
</body></html>'''


for locale, product_route in (('zh', 'event-photo'), ('en', 'event-photo/en')):
    for kind in ('support', 'privacy'):
        suffix = '.en' if locale == 'en' else ''
        markdown = (ROOT / 'content' / f'event-photo-{kind}{suffix}.md').read_text(encoding='utf-8')
        route = product_route + ('/privacy' if kind == 'privacy' else '')
        write_route(route, event_photo_page(kind, markdown, locale))

write_text(DIST / 'robots.txt', 'User-agent: *\nAllow: /\n' + (f'Sitemap: {public_url("/sitemap.xml")}\n' if SITE_URL else ''))

if SITE_URL:
    clusters = (
        (('/', '/zh/', '/en/'), (('zh-CN', '/zh/'), ('en', '/en/'), ('x-default', '/'))),
        (('/zh/terms/', '/en/terms/'), (('zh-CN', '/zh/terms/'), ('en', '/en/terms/'), ('x-default', '/zh/terms/'))),
        (('/zh/privacy/', '/en/privacy/'), (('zh-CN', '/zh/privacy/'), ('en', '/en/privacy/'), ('x-default', '/zh/privacy/'))),
        (('/event-photo/', '/event-photo/en/'), (('zh-CN', '/event-photo/'), ('en', '/event-photo/en/'), ('x-default', '/event-photo/'))),
        (('/event-photo/privacy/', '/event-photo/en/privacy/'), (('zh-CN', '/event-photo/privacy/'), ('en', '/event-photo/en/privacy/'), ('x-default', '/event-photo/privacy/'))),
    )
    entries = []
    for routes, alternates in clusters:
        alternate_links = ''.join(
            f'<xhtml:link rel="alternate" hreflang="{language}" href="{html.escape(public_url(path), quote=True)}"/>'
            for language, path in alternates
        )
        for route in routes:
            entries.append(f'<url><loc>{html.escape(public_url(route))}</loc>{alternate_links}</url>')
    # The corporate website is deployed independently under /company/ and is
    # intentionally excluded from this product-site mirror.
    entries.append(f'<url><loc>{html.escape(public_url("/company/"))}</loc></url>')
    sitemap = ('<?xml version="1.0" encoding="UTF-8"?>'
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
               'xmlns:xhtml="http://www.w3.org/1999/xhtml">'
               + ''.join(entries) + '</urlset>')
    write_text(DIST / 'sitemap.xml', sitemap)

print(f'Built bilingual static site: {DIST}')
