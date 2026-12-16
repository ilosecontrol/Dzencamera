#!/usr/bin/env python3
"""Dzencamera: build the blog from content/ into a deployable folder.

  python tools/build.py --out _site        # check + build the whole site into _site
  python tools/build.py --check            # only check articles, build nothing
  python tools/build.py --out X --preview  # local preview: drafts included, pages marked noindex

Articles: content/blog/<slug>.md (YAML front matter + Markdown body, Spanish).
Authors:  content/autores/<slug>.md (front matter + bio in Markdown).
Errors stop the build (the live site stays as it was). Warnings are printed only.
"""
import argparse, datetime as dt, html, json, math, os, re, shutil, sys
import markdown, yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 'https://dzencamera.com.ar'
HOME = 'index.html'  # page shell
SKIP = {'.git', '.github', 'content', 'tools', '.pages.yml', '_site', 'README.md', '.gitignore'}
SERVICES = {
    'gastronomia': ('/gastronomia/', 'Videos para gastronomía', 'Filmamos restaurantes, bares y cafés para que la gente elija tu lugar antes de entrar.'),
    'eventos': ('/eventos/', 'Filmación de eventos y streaming', 'Aftermovie, clips y transmisión en vivo de tu evento, con varias cámaras.'),
    'publicidad': ('/publicidad/', 'Videos publicitarios e institucionales', 'Publicidad que vende: primero el objetivo y el mercado, después la idea.'),
}
# One main topic per article. A topic gets its own page when it has MIN_TOPIC articles.
TOPICS = {
    'videos-publicitarios': ('Videos publicitarios', 'Artículos sobre videos publicitarios', 'Videos para marcas y negocios: ideas, ejemplos, presupuesto y cómo armar un buen brief.'),
    'redes': ('Redes y contenido viral', 'Artículos sobre redes y contenido viral', 'Reels, ideas y formatos: por qué algunos videos se comparten y otros no, y cómo hacer contenido para redes.'),
    'eventos': ('Eventos y streaming', 'Artículos sobre eventos y streaming', 'Filmación de eventos, aftermovies y transmisiones en vivo: cómo se preparan y qué conviene saber antes.'),
    'produccion': ('Cómo se hace un video', 'Cómo se hace un video por dentro', 'Guion, rodaje, equipo y edición: cómo se hace un video, paso a paso y sin palabras raras.'),
    'marketing': ('Marketing', 'Artículos sobre marketing', 'Estrategia, difusión, números e inteligencia artificial para que tus videos le sirvan al negocio.'),
}
MIN_TOPIC = 3
PLACEHOLDER = re.compile(r'\[(?:ARTÍCULO|TEXTO) DE PRUEBA')
MONTHS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
SHORT = re.compile(r'(?<![\w&;#])(\w{1,3}) (?=\S)')
YT = re.compile(r'(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/|embed/))([\w-]{11})')


def nb(t):
    """Bind 1-3 letter words to the next word (no hanging short words)."""
    out = []
    for p in re.split(r'(<[^>]+>)', t):
        if not p.startswith('<'):
            prev = None
            while prev != p:
                prev = p; p = SHORT.sub(r'\1&nbsp;', p)
            p = p.replace('Buenos Aires', 'Buenos&nbsp;Aires').replace(' &amp; ', '&nbsp;&amp;&nbsp;')
            p = re.sub(r'(Буэнос-|\be-)(?=\w)', r'\1&#8288;', p)   # no line break inside e-commerce
            p = re.sub(r'(?<!\w)((?:[A-ZÁÉÍÓÚÑА-Я]|им)\.) (?=\S)', r'\1&nbsp;', p)   # initials stay with the surname
            p = re.sub(r'(\d) (?=\w)', r'\1&nbsp;', p); p = re.sub(r'(\w) (?=\d{1,3}\b)', r'\1&nbsp;', p)
        out.append(p)
    return ''.join(out)


def esc(t): return html.escape(str(t or ''), quote=True)
def fdate(d): return '%d&nbsp;de&nbsp;%s de&nbsp;%d' % (d.day, MONTHS[d.month - 1], d.year)
def iso(d): return d.isoformat() + 'T00:00:00-03:00'  # Buenos Aires time, Google asks for a time zone
def truthy(v): return v is True or str(v).strip().lower() in ('true', 'yes', '1', 'si', 'sí')


def to_date(v):
    if isinstance(v, dt.datetime): return v.date()
    if isinstance(v, dt.date): return v
    if v in (None, ''): return None
    return dt.date.fromisoformat(str(v)[:10])


def read_md(path):
    s = open(path, encoding='utf-8').read()
    m = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)$', s, re.S)
    if not m: return {}, s
    return (yaml.safe_load(m.group(1)) or {}), m.group(2)


def table(m):
    """Wrap a table; on phones each row turns into a card, so cells carry their column name."""
    t = m.group(0); heads = [re.sub(r'<[^>]+>', '', x).strip() for x in re.findall(r'<th[^>]*>(.*?)</th>', t, re.S)]
    def row(r):
        i = iter(heads)
        return re.sub(r'<td', lambda _: '<td data-l="%s"' % next(i, ''), r.group(0))
    return '<div class="tbl%s">%s</div>' % ('' if len(heads) > 2 else ' two', re.sub(r'<tr>.*?</tr>', row, t, flags=re.S))


def md(text):
    h = markdown.markdown(text or '', extensions=['tables', 'sane_lists', 'attr_list'], output_format='html5')
    h = re.sub(r'<table>.*?</table>', table, h, flags=re.S)
    # external links open in a new tab
    h = re.sub(r'<a href="(https?://(?!dzencamera\.com\.ar)[^"]+)"', r'<a href="\1" target="_blank" rel="noopener"', h)
    return h


# ---------- loading + checks ----------
class Report:
    def __init__(self): self.err, self.warn = [], []
    def e(self, f, msg): self.err.append('%s: %s' % (f, msg))
    def w(self, f, msg): self.warn.append('%s: %s' % (f, msg))


def load_authors(rep, preview=False):
    out = {}
    d = os.path.join(ROOT, 'content', 'autores')
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not fn.endswith('.md'): continue
        fm, body = read_md(os.path.join(d, fn)); slug = fn[:-3]
        fm['slug'] = slug; fm['body'] = body
        if truthy(fm.get('publish', True)) and PLACEHOLDER.search(body or '') and not preview: rep.e('autores/' + fn, 'la biografía todavía tiene una marca de prueba')
        for k in ('name', 'job_title', 'person_id'):
            if not fm.get(k): rep.e('autores/' + fn, 'falta el campo "%s"' % k)
        out[slug] = fm
    return out


def load_posts(rep, authors, preview=False):
    posts = []
    d = os.path.join(ROOT, 'content', 'blog')
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not fn.endswith('.md'): continue
        f = 'blog/' + fn
        try: fm, body = read_md(os.path.join(d, fn))
        except Exception as ex: rep.e(f, 'no se puede leer el archivo: %s' % ex); continue
        if truthy(fm.get('draft')) and not preview: rep.w(f, 'borrador: no se publica'); continue
        slug = fn[:-3]; fm['slug_field'] = fm.get('slug'); fm['slug'] = slug; fm['body'] = body
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug): rep.e(f, 'el nombre del archivo solo puede tener a-z, 0-9 y guiones')
        t = (fm.get('title') or '').strip(); ds = (fm.get('description') or '').strip()
        if not t: rep.e(f, 'falta el título')
        elif not 25 <= len(t) <= 65: rep.e(f, 'título de %d caracteres: tiene que tener entre 25 y 65' % len(t))
        if not ds: rep.e(f, 'falta la descripción')
        elif not 70 <= len(ds) <= 160: rep.e(f, 'descripción de %d caracteres: tiene que tener entre 70 y 160' % len(ds))
        try: fm['date'] = to_date(fm.get('date')); fm['updated'] = to_date(fm.get('updated')) or fm['date']
        except ValueError: rep.e(f, 'fecha inválida'); continue
        if not fm['date']: rep.e(f, 'falta la fecha')
        elif fm['updated'] < fm['date']: rep.e(f, 'la fecha de actualización es anterior a la de publicación')
        if fm.get('author') not in authors: rep.e(f, 'autor desconocido: "%s"' % fm.get('author'))
        if fm.get('service') not in SERVICES: rep.e(f, 'falta el servicio relacionado (gastronomia, eventos o publicidad)')
        if fm.get('topic') not in TOPICS: rep.e(f, 'falta el tema (%s)' % ', '.join(TOPICS))
        if fm.get('slug_field') and fm['slug_field'] != slug: rep.w(f, 'la dirección es la del archivo: /blog/%s/' % slug)
        if not preview:
            au = authors.get(fm.get('author')) or {}
            if au and 'publish' in au and not truthy(au['publish']): rep.e(f, 'la página del autor no está publicada')
            if PLACEHOLDER.search(body or ''): rep.e(f, 'el texto todavía tiene una marca de prueba')
        if not (fm.get('summary') or '').strip(): rep.e(f, 'falta el resumen ("En resumen")')
        if fm.get('cover') and not (fm.get('cover_alt') or '').strip(): rep.e(f, 'la portada no tiene texto alternativo')
        if not fm.get('cover'): rep.w(f, 'sin portada: se usa la imagen general del sitio')
        faq = fm.get('faq') or []
        if len([q for q in faq if (q or {}).get('question') and (q or {}).get('answer')]) < 3: rep.e(f, 'el FAQ necesita al menos 3 preguntas con respuesta')
        for v in fm.get('videos') or []:
            v = v or {}
            if not YT.search(v.get('url') or ''): rep.e(f, 'video: link de YouTube inválido "%s"' % v.get('url'))
            if not v.get('title'): rep.e(f, 'video: falta el título')
            if not to_date(v.get('upload_date')): rep.e(f, 'video: falta la fecha de subida a YouTube')
            if v.get('duration') and not re.fullmatch(r'\d{1,3}:\d{2}', str(v['duration'])): rep.e(f, 'video: duración en formato mm:ss, por ejemplo 1:25')
        b = body or ''
        if re.search(r'^#\s', b, re.M) or '<h1' in b.lower(): rep.e(f, 'el texto no puede tener otro título H1 (usá ## para subtítulos)')
        for alt, src in re.findall(r'!\[([^\]]*)\]\(([^)]+)\)', b):
            if not alt.strip(): rep.e(f, 'imagen sin texto alternativo: %s' % src)
        if re.search(r'<img(?![^>]*\balt="[^"]+")', b): rep.e(f, 'imagen HTML sin texto alternativo')
        allt = ' '.join([t, ds, fm.get('summary') or '', b] + ['%s %s' % ((q or {}).get('question', ''), (q or {}).get('answer', '')) for q in faq])
        if re.search('[А-Яа-яЁё]', allt): rep.e(f, 'hay letras rusas en el texto: el artículo se publica en español')
        if SERVICES.get(fm.get('service'), ('#',))[0] not in b and not re.search(r'\]\(/(gastronomia|eventos|publicidad)/\)', b):
            rep.w(f, 'el texto no enlaza a ninguna página de servicio (la tarjeta del servicio sí se agrega sola)')
        words = len(re.findall(r'\w+', re.sub(r'<[^>]+>', ' ', b)))
        if words < 500: rep.w(f, 'texto corto: %d palabras' % words)
        fm['words'] = words
        posts.append(fm)
    slugs = [p['slug'] for p in posts]
    for s in set(slugs):
        if slugs.count(s) > 1: rep.e('blog/' + s, 'dos artículos con la misma dirección')
    posts.sort(key=lambda p: p['date'] or dt.date.min, reverse=True)
    return posts


# ---------- page shell from the Spanish home page ----------
def shell(title, desc, url, og_type='website', image=None, image_alt=None):
    s = open(os.path.join(ROOT, HOME), encoding='utf-8').read()
    s = re.sub(r'<title>.*?</title>', '<title>%s</title>' % esc(title), s, 1)
    for k, v in [('name="description"', desc), ('property="og:description"', desc), ('property="og:title"', title), ('property="og:url"', url), ('property="og:type"', og_type)]:
        s = re.sub(r'(<meta %s content=")[^"]*' % k, lambda m, v=v: m.group(1) + esc(v), s, 1)
    if image:
        img = image if image.startswith('http') else BASE + image
        s = re.sub(r'(<meta property="og:image" content=")[^"]*', lambda m: m.group(1) + esc(img), s, 1)
        s = re.sub(r'(<meta name="twitter:image" content=")[^"]*', lambda m: m.group(1) + esc(img), s, 1)
        s = re.sub(r'\n<meta property="og:image:(width|height)"[^>]*>', '', s)
        s = re.sub(r'(<meta property="og:image:alt" content=")[^"]*', lambda m: m.group(1) + esc(image_alt or title), s, 1)
    s = re.sub(r'(<link rel="canonical" href=")[^"]*', lambda m: m.group(1) + url, s, 1)
    s = re.sub(r'\n<link rel="alternate" hreflang="(en|ru)"[^>]*>', '', s)
    for hl in ('es', 'x-default'):
        s = re.sub(r'(<link rel="alternate" hreflang="%s" href=")[^"]*' % hl, lambda m: m.group(1) + url, s, 1)
    s = s.replace('<a href="/" aria-current="page">Inicio</a>', '<a href="/">Inicio</a>', 1)
    s = s.replace('<a href="/" hreflang="es" lang="es" aria-current="page">', '<a href="/" hreflang="es" lang="es">', 1)
    return s


def set_graph(s, nodes):
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S)
    data = json.loads(m.group(1))
    keep = [n for n in data['@graph'] if n.get('@type') in ('Organization', 'Person', 'WebSite', 'LocalBusiness', 'ProfessionalService')
            or (isinstance(n.get('@type'), list))]
    data['@graph'] = keep + nodes
    return s[:m.start(1)] + json.dumps(data, ensure_ascii=False, indent=2) + s[m.end(1):]


def hero(s, crumbs, h1, sub, lead):
    cr = '<nav class="crumbs" aria-label="Breadcrumb">' + '<span>/</span>'.join(
        ('<a href="%s">%s</a>' % (u, esc(n)) if u else esc(n)) for n, u in crumbs) + '</nav>\n    '
    s = re.sub(r'<h1>.*?</h1>', lambda m: cr + '<h1>' + nb(esc(h1)) + ('<span class="h1-sub">' + sub + '</span>' if sub else '') + '</h1>', s, 1, flags=re.S)
    s = re.sub(r'<p class="lead">.*?</p>', lambda m: '<p class="lead">' + nb(lead) + '</p>', s, 1, flags=re.S)
    return s


def body_swap(s, content, extra_css, loc):
    b0 = s.index('<div class="wrap">\n\n<section'); b1 = s.index('<footer>')
    s = s[:b0] + '<div class="wrap">\n\n' + content + '\n\n' + s[b1:]
    s = s.replace('.wa-float.is-hidden{', extra_css + '\n.wa-float.is-hidden{', 1)
    s = s.replace('data-loc="hero"', 'data-loc="%s"' % loc, 1)
    return s


def bc(url, items):
    return {'@type': 'BreadcrumbList', '@id': url + '#breadcrumb', 'itemListElement': [
        {'@type': 'ListItem', 'position': i + 1, 'name': n, 'item': BASE + u} for i, (n, u) in enumerate(items)]}


def faq_html(faq, kick):
    items = ''.join('\n    <details><summary>%s</summary>%s</details>' % (nb(esc(q['question'])), nb(md(q['answer']))) for q in faq)
    kicker = '\n  <span class="kicker mono"><span class="rec"><i></i>%s</span> · Preguntas</span>' % kick if kick else ''  # articles: no label, only the heading
    return '<section id="faq">%s\n  <h2>Preguntas frecuentes</h2>\n  <div class="faq">%s\n  </div>\n</section>' % (kicker, items)


CSS = ('.crumbs{position:relative;z-index:2;font-family:"JetBrains Mono",ui-monospace,monospace;font-size:12px;letter-spacing:.08em;color:var(--dim);margin:0 0 14px}.crumbs a{color:var(--muted)}.crumbs a:hover{color:var(--text)}.crumbs span{margin:0 8px}'
       '.post{max-width:720px}.post h2{font-size:clamp(23px,3vw,30px);margin:44px 0 16px;max-width:none}.post h3{margin:28px 0 10px}'
       '.post p,.post li{color:var(--muted);font-size:17px;line-height:1.7}.post strong{color:var(--text)}.post ul,.post ol{padding-left:22px}'
       '.post a{color:var(--text);border-bottom:1px solid rgba(255,49,49,.6)}.post a:hover{border-color:var(--red)}'
       '.post img{max-width:100%;height:auto;border-radius:16px;display:block;margin:24px 0}.post blockquote{margin:24px 0;padding:4px 0 4px 18px;border-left:2px solid var(--red)}'
       '.tbl{overflow-x:auto;margin:24px 0;border:1px solid var(--line);border-radius:16px}.tbl table{border-collapse:collapse;width:100%;min-width:480px;font-size:15px}'
       '.tbl th,.tbl td{padding:12px 16px;text-align:left;border-bottom:1px solid var(--line);color:var(--muted)}.tbl th{color:var(--text);background:var(--card);font-weight:600}.tbl tr:last-child td{border-bottom:0}'
       '@media (max-width:600px){.tbl{overflow:visible}.tbl table{min-width:0;display:block}.tbl thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}.tbl tbody,.tbl tr,.tbl td{display:block}'
       '.tbl tr{padding:14px 16px;border-bottom:1px solid var(--line)}.tbl tr:last-child{border-bottom:0}.tbl td{padding:0;border:0}.tbl td:first-child{color:var(--text);font-weight:600;margin-bottom:4px}'
       '.tbl:not(.two) td:not(:first-child){margin-top:6px}.tbl:not(.two) td:not(:first-child)::before{content:attr(data-l) ": ";color:var(--dim)}}'
       '.topics{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 24px}.topics a{font-family:"JetBrains Mono",ui-monospace,monospace;font-size:12.5px;padding:7px 14px;border:1px solid var(--line);border-radius:999px;color:var(--muted)}'
       '.topics a:hover,.topics a[aria-current]{color:var(--text);border-color:rgba(255,49,49,.6)}.pmeta .tp,.topics a{border:1px solid var(--red);border-radius:999px;color:var(--text);transition:background .16s ease}.pmeta{align-items:center}.pmeta .tp{padding:4px 12px}.topics a[aria-current]{background:var(--red);color:#fff}@media (hover:hover){.pmeta a.tp:hover,.topics a:hover{background:var(--red);color:#fff}}'
       '.pmeta{display:flex;flex-wrap:wrap;gap:6px 14px;font-family:"JetBrains Mono",ui-monospace,monospace;font-size:12.5px;letter-spacing:.04em;color:var(--dim);margin:0 0 18px}'
       '.pmeta a{color:var(--muted);border-bottom:1px solid rgba(255,49,49,.5)}'
       '.cover{margin:0 0 8px;border-radius:24px;overflow:hidden;border:1px solid var(--line)}.cover img{display:block;width:100%;height:auto}.post .cover{margin:0 0 28px}.post .cover img{margin:0;border-radius:0}'
       '.yt{position:relative;aspect-ratio:16/9;border-radius:16px;overflow:hidden;margin:24px 0;border:1px solid var(--line)}.yt iframe{position:absolute;inset:0;width:100%;height:100%;border:0}'
       '.svc-card{display:block;margin:44px 0 0;max-width:720px}.svc-card .pl{transition:border-color .2s}.svc-card:hover .pl{border-color:rgba(255,49,49,.6)}.svc-card .pl p{color:var(--muted);margin:0 0 12px}.svc-card .go{color:var(--text)}'
       '.posts{display:grid;gap:16px}.posts a.pl{display:block}.posts a.pl:hover{border-color:rgba(255,49,49,.6)}.posts .pmeta{margin:0 0 10px}.posts h2{font-size:22px;margin:0 0 10px;max-width:none}.posts p{color:var(--muted);margin:0}.posts a[hidden]{display:none!important}.posts a.pic{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:30px;padding:18px 30px 18px 18px;align-items:center}.posts a.pic>img{display:block;width:100%;height:auto;border-radius:16px}@media (max-width:760px){.posts a.pic{grid-template-columns:minmax(0,1fr);gap:0;padding:0;overflow:hidden}.posts a.pic>img{border-radius:0}.posts a.pic>div{padding:22px}}'
       '.au{display:flex;gap:36px;align-items:flex-start}.au img{width:300px;height:auto;border-radius:24px;object-fit:cover;flex:none;border:1px solid var(--line)}.au .post>p:first-child{margin-top:0}'
       '.post ul.links{padding:0}.links{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0 0;padding:0;list-style:none}.links a{display:inline-block;padding:8px 14px;border:1px solid var(--line);border-radius:999px;color:var(--text);font-size:14px}'
       '@media (max-width:600px){.au{flex-direction:column;gap:24px}.au img{width:100%}.post p,.post li{font-size:16px}}')


def video_parts(url, videos, rep_name):
    nodes, embeds = [], {}
    for v in videos or []:
        vid = YT.search(v['url']).group(1)
        n = {'@type': 'VideoObject', '@id': url + '#video-' + vid, 'name': v['title'], 'description': v.get('description') or v['title'],
             'thumbnailUrl': 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid, 'uploadDate': iso(to_date(v['upload_date'])),
             'contentUrl': 'https://www.youtube.com/watch?v=' + vid, 'embedUrl': 'https://www.youtube.com/embed/' + vid,
             'publisher': {'@id': BASE + '/#organization'}}
        if v.get('duration'):
            mnt, sec = str(v['duration']).split(':'); n['duration'] = 'PT%dM%dS' % (int(mnt), int(sec))
        nodes.append(n)
        embeds[vid] = '<div class="yt"><iframe src="https://www.youtube-nocookie.com/embed/%s" title="%s" loading="lazy" allow="accelerometer; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe></div>' % (vid, esc(v['title']))
    return nodes, embeds


def topic_url(k, pages): return '/blog/tema/%s/' % k if k in pages else '/blog/#' + k


def topic_label(p, pages, link=True):
    n = TOPICS[p['topic']][0]
    return '<a class="tp" href="%s">%s</a>' % (topic_url(p['topic'], pages), n) if link else '<span class="tp">%s</span>' % n


def build_post(p, authors, pages):
    url = BASE + '/blog/%s/' % p['slug']; a = authors[p['author']]; svc = SERVICES[p['service']]
    aurl = '/autor/%s/' % a['slug']
    s = shell(p['title'] + ' | Dzencamera', p['description'], url, 'article', p.get('cover'), p.get('cover_alt'))
    mins = max(1, math.ceil(p['words'] / 200))
    sub = '<span class="pmeta">%s<span>%s</span>%s<span>%d min de lectura</span><span>Por <a href="%s">%s</a></span></span>' % (
        topic_label(p, pages), fdate(p['date']), ('<span>Actualizado: %s</span>' % fdate(p['updated'])) if p['updated'] != p['date'] else '', mins, aurl, esc(a['name']))
    s = hero(s, [('Inicio', '/'), ('Blog', '/blog/')], p['title'], '', esc(p['summary'].strip()))
    s = s.replace('<span class="h1-sub"></span>', '')
    s = s.replace('<p class="lead">', sub.replace('class="pmeta"', 'class="pmeta" style="margin-top:4px"') + '\n    <p class="lead">', 1)
    vnodes, embeds = video_parts(url, p.get('videos'), p['slug'])
    body = md(p['body'])
    # {{video:ID}} or a bare YouTube link on its own line becomes an embed; listed videos not placed in the text go after it
    used = set()
    def emb(m):
        vid = m.group(1); used.add(vid)
        return embeds.get(vid, '')
    body = re.sub(r'<p>\{\{video:([\w-]{11})\}\}</p>', emb, body)
    body = re.sub(r'<p>(?:<a href="[^"]*">)?https?://\S*?(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/))([\w-]{11})\S*?(?:</a>)?</p>', emb, body)
    rest = ''.join(e for v, e in embeds.items() if v not in used)
    cover = ''
    if p.get('cover'):
        cover = '<figure class="cover"><img src="%s" alt="%s" width="1200" height="675"></figure>\n' % (esc(p['cover']), esc(p['cover_alt']))
    card = ('<a class="svc-card" href="%s"><div class="pl"><span class="tag mono"><b>●</b> Servicio</span><h3>%s</h3><p>%s</p><span class="go">Ver el servicio&nbsp;→</span></div></a>'
            % (svc[0], nb(esc(svc[1])), nb(esc(svc[2]))))
    content = ('<section class="post-wrap" style="padding-top:56px">\n<article class="post">\n' + cover + nb(body) + rest + '\n</article>\n' + card + '\n</section>\n\n' + faq_html(p['faq'], None))
    s = body_swap(s, content, CSS, 'blog-' + p['slug'])
    org = {'@id': BASE + '/#organization'}
    post = {'@type': 'BlogPosting', '@id': url + '#article', 'headline': p['title'], 'description': p['description'], 'inLanguage': 'es', 'articleSection': TOPICS[p['topic']][0],
            'datePublished': iso(p['date']), 'dateModified': iso(p['updated']), 'author': {'@id': a['person_id']},
            'publisher': org, 'mainEntityOfPage': {'@id': url + '#webpage'}, 'isPartOf': {'@id': BASE + '/blog/#blog'},
            'image': (BASE + p['cover']) if p.get('cover') else BASE + '/og.jpg', 'wordCount': p['words'],
            'about': {'@id': BASE + svc[0] + '#service'}}
    if vnodes: post['video'] = [{'@id': n['@id']} for n in vnodes]
    nodes = [{'@type': 'WebPage', '@id': url + '#webpage', 'url': url, 'name': p['title'], 'description': p['description'], 'inLanguage': 'es',
              'isPartOf': {'@id': BASE + '/#website'}, 'breadcrumb': {'@id': url + '#breadcrumb'}, 'mainEntity': {'@id': url + '#article'}},
             post, bc(url, [('Inicio', '/'), ('Blog', '/blog/'), (p['title'], '/blog/%s/' % p['slug'])]),
             {'@type': 'FAQPage', '@id': url + '#faq', 'url': url, 'inLanguage': 'es', 'isPartOf': {'@id': url + '#webpage'},
              'mainEntity': [{'@type': 'Question', 'name': q['question'], 'acceptedAnswer': {'@type': 'Answer', 'text': re.sub(r'<[^>]+>', '', md(q['answer'])).strip()}} for q in p['faq']]}] + vnodes
    s = set_graph(s, nodes)
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S); data = json.loads(m.group(1))
    for n in data['@graph']:  # the article author points to the author page
        if n.get('@id') == a['person_id']: n['url'] = BASE + aurl
    return s[:m.start(1)] + json.dumps(data, ensure_ascii=False, indent=2) + s[m.end(1):]


def card_list(posts, authors):
    out = []
    for p in posts:
        pic = '<img src="%s" alt="%s" width="1200" height="675" loading="lazy">' % (esc(p['cover']), esc(p['cover_alt'])) if p.get('cover') else ''
        out.append('\n    <a class="pl%s" data-t="%s" href="/blog/%s/">%s<div><span class="pmeta">%s<span>%s</span><span>%s</span></span><h2>%s</h2><p>%s</p></div></a>'
                   % (' pic' if pic else '', p['topic'], p['slug'], pic, topic_label(p, (), False), fdate(p['date']), esc(authors[p['author']]['name']), nb(esc(p['title'])), nb(esc(p['description']))))
    return '<div class="posts">' + ''.join(out) + '\n  </div>'


def topic_nav(posts, pages, cur=None):
    """Topics that have articles. Small topics filter the list in place, big ones have their own page."""
    ks = [k for k in TOPICS if any(p['topic'] == k for p in posts)]
    a = lambda u, n, k: '<a href="%s" data-f="%s"%s>%s</a>' % (u, k, ' aria-current="true"' if k == (cur or '') else '', n)
    return '<nav class="topics" aria-label="Temas">' + a('/blog/', BLOG['all'], '') + ''.join(a(topic_url(k, pages), TOPICS[k][0], k) for k in ks) + '</nav>\n  '


FILTER_JS = """<script>(function(){var n=document.querySelectorAll('.topics a'),c=document.querySelectorAll('.posts a[data-t]');
function f(){var t=location.hash.slice(1),ok=[].some.call(n,function(a){return a.dataset.f===t});if(!ok)t='';
c.forEach(function(x){x.hidden=!!t&&x.dataset.t!==t});n.forEach(function(a){a.dataset.f===t?a.setAttribute('aria-current','true'):a.removeAttribute('aria-current')})}
n.forEach(function(a){if(a.dataset.f&&a.getAttribute('href').indexOf('#')<0)return;a.addEventListener('click',function(e){e.preventDefault();history.replaceState(null,'',a.dataset.f?'#'+a.dataset.f:location.pathname);f()})});
addEventListener('hashchange',f);f()})()</script>"""


def build_topic(k, posts, authors, pages):
    n, h1, d = TOPICS[k]; path = '/blog/tema/%s/' % k; url = BASE + path; t = h1 + ' | Dzencamera'
    mine = [p for p in posts if p['topic'] == k]
    s = hero(shell(t, d, url), [('Inicio', '/'), ('Blog', '/blog/')], h1, '', esc(d))
    s = body_swap(s, '<section style="padding-top:56px">\n  ' + topic_nav(posts, pages, k) + card_list(mine, authors) + '\n</section>', CSS, 'blog-tema-' + k)
    return set_graph(s, [{'@type': 'CollectionPage', '@id': url + '#webpage', 'url': url, 'name': t, 'description': d, 'inLanguage': 'es',
        'isPartOf': {'@id': BASE + '/#website'}, 'breadcrumb': {'@id': url + '#breadcrumb'}, 'hasPart': [{'@id': BASE + '/blog/%s/#article' % p['slug']} for p in mine]},
        bc(url, [('Inicio', '/'), ('Blog', '/blog/'), (n, path)])])


# Texts of the blog home page.
BLOG = {'title': 'Blog sobre video, contenido y redes | Dzencamera', 'all': 'Todos', 'h1': 'Cómo hacer videos que den ganas de ver hasta el final',
        'sub': 'el blog de Dzencamera sobre contenido, videos publicitarios y rodajes', 'kick': 'Artículos', 'h2': 'Artículos por tema',
        'desc': 'Cómo hacer videos que la gente quiera ver: ideas, contenido viral, videos publicitarios, eventos y rodajes. El blog de una productora de Buenos Aires.',
        'lead': 'Te contamos cómo encontrar una idea, filmarla y lograr que la vean. Por qué algunos videos se comparten y otros no, cómo es un rodaje por dentro y qué le sirve a un negocio. En criollo y con ejemplos de nuestro trabajo.',
        'faq': [
            {'question': '¿Para quién es este blog?', 'answer': 'Para dueños de negocios, gente de marketing, creadores de contenido y cualquiera que quiera hacer mejores videos. No hace falta saber de filmación: si aparece un término raro, lo explicamos.'},
            {'question': '¿Quién escribe los artículos?', 'answer': 'El equipo de Dzencamera. Cada artículo lleva la firma de su autor, y en su página podés ver su experiencia y sus proyectos.'},
            {'question': '¿Por qué no publican precios?', 'answer': 'Porque el costo depende del objetivo, la idea y los días de rodaje. Te explicamos de qué se compone el presupuesto y, si querés, cotizamos tu proyecto.'},
            {'question': '¿Puedo proponer un tema o hacer una pregunta?', 'answer': 'Sí. Escribinos por WhatsApp y contanos qué te gustaría saber sobre videos y contenido. Te respondemos, y si la pregunta da para más, la convertimos en un artículo.'},
        ]}


def build_index(posts, authors, pages):
    url = BASE + '/blog/'; t, d, faq = BLOG['title'], BLOG['desc'], BLOG['faq']
    s = shell(t, d, url)
    s = hero(s, [('Inicio', '/'), ('Blog', None)], BLOG['h1'], nb(esc(BLOG['sub'])), esc(BLOG['lead']))
    content = ('<section style="padding-top:56px">\n  <span class="kicker mono"><span class="rec"><i></i>01</span> · %s</span>\n  <h2>%s</h2>\n  ' % (BLOG['kick'], nb(esc(BLOG['h2'])))
               + topic_nav(posts, pages) + card_list(posts, authors) + '\n</section>' + FILTER_JS + ('\n\n' + faq_html(faq, '02') if faq else ''))
    s = body_swap(s, content, CSS, 'blog')
    items = [{'@type': 'BlogPosting', '@id': BASE + '/blog/%s/#article' % p['slug'], 'url': BASE + '/blog/%s/' % p['slug'], 'headline': p['title'], 'datePublished': iso(p['date']), 'dateModified': iso(p['updated']),
              'image': BASE + (p.get('cover') or '/og.jpg'), 'articleSection': TOPICS[p['topic']][0], 'author': {'@id': authors[p['author']]['person_id']}} for p in posts]
    nodes = [{'@type': 'Blog', '@id': url + '#blog', 'url': url, 'name': 'Blog de Dzencamera', 'description': d, 'inLanguage': 'es', 'publisher': {'@id': BASE + '/#organization'},
              'isPartOf': {'@id': BASE + '/#website'}, 'blogPost': items},
             {'@type': 'CollectionPage', '@id': url + '#webpage', 'url': url, 'name': t, 'description': d, 'inLanguage': 'es', 'isPartOf': {'@id': BASE + '/#website'},
              'breadcrumb': {'@id': url + '#breadcrumb'}, 'mainEntity': {'@id': url + '#blog'}},
             bc(url, [('Inicio', '/'), ('Blog', '/blog/')])]
    if faq: nodes.append({'@type': 'FAQPage', '@id': url + '#faq', 'url': url, 'inLanguage': 'es', 'isPartOf': {'@id': url + '#webpage'},
                          'mainEntity': [{'@type': 'Question', 'name': q['question'], 'acceptedAnswer': {'@type': 'Answer', 'text': re.sub(r'<[^>]+>', '', md(q['answer'])).strip()}} for q in faq]})
    return set_graph(s, nodes)


# Labels of the author page. The Russian set is only for the draft preview shown before translating.
AUTHOR_TXT = {'home': 'Inicio', 'crumb': 'Autor', 'at': 'en', 'about': 'Perfil', 'about_h': 'Sobre el autor', 'langs': 'Idiomas', 'xp': 'Trayectoria', 'xp_h': 'Experiencia', 'pr': 'Casos', 'pr_h': 'Proyectos',
              'res': 'Números', 'res_h': 'Resultados', 'st': 'Enfoque', 'st_h': 'Fortalezas', 'tp_h': 'Sobre qué escribe', 'edu': 'Estudios', 'edu_h': 'Formación', 'art': 'Artículos', 'art_h': 'Artículos', 'faq': 'Preguntas', 'faq_h': 'Preguntas frecuentes'}
AUTHOR_CSS = ('.pl.xp{padding:6px 30px}.xp .row{display:grid;grid-template-columns:120px minmax(0,1fr);gap:4px 28px;padding:22px 0;border-bottom:1px solid var(--line)}.xp .row:last-child{border-bottom:0}.xp .per{font-family:"JetBrains Mono",ui-monospace,monospace;font-size:13px;color:var(--dim);padding-top:5px}'
              '.xp h3,.prj h3{margin:0 0 4px;font-size:20px}.xp h3 a{border-bottom:1px solid rgba(255,49,49,.6)}.xp h3 a:hover{border-color:var(--red)}.xp .co{color:var(--text);margin:0 0 6px;font-size:15px}.xp p,.prj p{color:var(--muted);margin:0;line-height:1.6}'
              '.au-act{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:24px}.au-act .links{margin:0}.btn-o,.au-act .links a,.prj .links a{border:1px solid var(--red);color:var(--text);transition:background .16s ease,color .16s ease}.btn-o,.au-act .links a{display:inline-block;padding:13px 22px;border-radius:999px;font-weight:600;font-size:15px}'
              '@media (hover:hover){.btn-o:hover,.au-act .links a:hover,.prj .links a:hover{background:var(--red);color:#fff}}.btn-o:active,.au-act .links a:active,.prj .links a:active{background:var(--red);color:#fff}'
              '.prj{display:grid;gap:16px;grid-template-columns:repeat(3,minmax(0,1fr))}.prj .pl{display:flex;flex-direction:column;gap:12px}.prj .links{margin:auto 0 0;padding-top:8px}'
              '.res{display:grid;gap:16px;grid-template-columns:repeat(3,minmax(0,1fr))}.res .pl{padding:24px}.res b{display:block;font-weight:800;font-size:clamp(28px,3.6vw,38px);line-height:1.1;letter-spacing:-.02em;color:var(--red);margin:0 0 10px;white-space:nowrap}.res span{display:block;color:var(--muted);line-height:1.5}.res em{display:block;font-style:normal;font-family:"JetBrains Mono",ui-monospace,monospace;font-size:12px;color:var(--dim);margin-top:12px}'
              '.two-l{display:grid;gap:16px;grid-template-columns:1fr 1fr}.two-l h3{margin:0 0 16px;font-size:20px}.two-l ul{list-style:none;margin:0;padding:0;display:grid;gap:12px}.two-l li{position:relative;padding-left:20px;color:var(--muted);line-height:1.55}.two-l li::before{content:"";position:absolute;left:0;top:.6em;width:7px;height:7px;border-radius:50%;background:var(--red)}'
              '.lng{color:var(--muted);margin:18px 0 0}.lng b{color:var(--text);font-weight:600}'
              '@media (max-width:860px){.prj,.two-l{grid-template-columns:minmax(0,1fr)}.res{grid-template-columns:repeat(2,minmax(0,1fr))}}@media (max-width:600px){.xp .row{grid-template-columns:minmax(0,1fr)}.pl.xp{padding:4px 22px}.xp .per{padding:0}.xp .per:empty{display:none}.prj .pl,.two-l .pl{padding:22px}.res{gap:12px}.res .pl{padding:18px}.res b{font-size:27px}.res span{font-size:15px}}@media (max-width:380px){.res .pl{padding:16px 14px}.res b{font-size:23px}}')


def ext(u): return ' target="_blank" rel="noopener"' if u.startswith('http') else ''
def pills(ls, rel=None): return ''.join('<li><a href="%s"%s>%s</a></li>' % (esc(l['url']), ' target="_blank" rel="noopener me"' if rel else ext(l['url']), nb(esc(l['label']))) for l in ls or [] if l and l.get('url'))


def build_author(a, posts):
    T = dict(AUTHOR_TXT); t_ = lambda v: nb(esc(v))
    if truthy(a.get('autora')): T.update(crumb='Autora', about_h='Sobre la autora')
    url = BASE + '/autor/%s/' % a['slug']; mine = [p for p in posts if p['author'] == a['slug']]
    t = '%s, %s | Dzencamera' % (a['name'], a['job_title']); d = (a.get('description') or '').strip() or '%s, %s.' % (a['name'], a['job_title'])
    s = shell(t, d, url, 'profile', a.get('photo'), a['name'])
    s = hero(s, [(T['home'], '/'), ('Blog', '/blog/'), (T['crumb'], None)], a['name'], '%s %s&nbsp;Dzencamera' % (t_(a['job_title']), T['at']), esc(d))
    s = re.sub(r'\s*<a class="hero-cta".*?</a>', '', s, 1, flags=re.S)  # the author page asks to write on LinkedIn instead
    parts = []
    def sec(kick, h, inner):
        parts.append('<section%s>\n  <span class="kicker mono"><span class="rec"><i></i>%02d</span> · %s</span>\n  <h2>%s</h2>\n  %s\n</section>' % ('' if parts else ' style="padding-top:56px"', len(parts) + 1, nb(T[kick]), nb(T[h]), inner))
    photo = '<img src="%s" alt="%s" width="800" height="1203">' % (esc(a['photo']), esc(', '.join([a['name'], a['job_title']]))) if a.get('photo') else ''
    c = a.get('contact') or {}
    links = pills([l for l in a.get('links') or [] if l.get('url') != c.get('url')], 'me')
    cta = '<a class="btn-o" href="%s" target="_blank" rel="noopener me">%s&nbsp;→</a>' % (esc(c['url']), t_(c['label'])) if c.get('url') else ''
    sec('about', 'about_h', '<div class="au">%s<div><div class="post">%s%s</div><div class="au-act">%s%s</div></div></div>' % (photo, nb(md(a['body'])),
        '<p class="lng"><b>%s:</b> %s</p>' % (T['langs'], t_(', '.join(a['languages']))) if a.get('languages') else '', cta, '<ul class="links">%s</ul>' % links if links else ''))
    def rows(items):
        return '<div class="pl xp">' + ''.join('\n    <div class="row"><span class="per">%s</span><div><h3>%s</h3>%s<p>%s</p></div></div>' % (
            t_(per), '<a href="%s"%s>%s</a>' % (esc(u), ext(u), t_(n)) if u else t_(n), '<p class="co">%s</p>' % t_(role) if role else '', t_(txt)) for n, u, role, per, txt in items) + '\n  </div>'
    if a.get('experience'): sec('xp', 'xp_h', rows([(x['company'], x.get('url'), x.get('role'), x.get('period'), x['text']) for x in a['experience']]))
    if a.get('results'):
        sec('res', 'res_h', '<div class="res">' + ''.join('\n    <div class="pl"><b>%s</b><span>%s</span><em>%s</em></div>' % (t_(x['value']), t_(x['label']), t_(x.get('company'))) for x in a['results']) + '\n  </div>')
    if a.get('projects'):
        sec('pr', 'pr_h', '<div class="prj">' + ''.join('\n    <div class="pl"><h3>%s</h3><p>%s</p><ul class="links">%s</ul></div>' % (t_(x['name']), t_(x['text']), pills(x.get('links'))) for x in a['projects']) + '\n  </div>')
    cols = [(T[h], a.get(k)) for h, k in (('st_h', 'strengths'), ('tp_h', 'topics')) if a.get(k)]
    if cols:
        sec('st', 'st_h' if a.get('strengths') else 'tp_h', '<div class="two-l">' + ''.join('<div class="pl">%s<ul>%s</ul></div>' % ('<h3>%s</h3>' % nb(h) if i else '', ''.join('<li>%s</li>' % t_(x) for x in xs)) for i, (h, xs) in enumerate(cols)) + '</div>')
    if a.get('education'): sec('edu', 'edu_h', rows([(x['name'], x.get('url'), None, x.get('year'), x.get('text')) for x in a['education']]))
    if mine: sec('art', 'art_h', card_list(mine, {a['slug']: a}))
    faq = [q for q in a.get('faq') or [] if q and q.get('question') and q.get('answer')]
    if faq: parts.append(faq_html(faq, '%02d' % (len(parts) + 1)).replace('Preguntas frecuentes', T['faq_h']).replace('· Preguntas<', '· %s<' % T['faq']))
    s = body_swap(s, '\n\n'.join(parts), CSS + AUTHOR_CSS, 'autor')
    person = {'@id': a['person_id']}
    nodes = [{'@type': 'ProfilePage', '@id': url + '#webpage', 'url': url, 'name': t, 'description': d, 'inLanguage': 'es', 'isPartOf': {'@id': BASE + '/#website'},
              'breadcrumb': {'@id': url + '#breadcrumb'}, 'mainEntity': person, **({'dateModified': iso(to_date(a['updated']))} if a.get('updated') else {})}, bc(url, [(T['home'], '/'), ('Blog', '/blog/'), (a['name'], '/autor/%s/' % a['slug'])])]
    if faq: nodes.append({'@type': 'FAQPage', '@id': url + '#faq', 'url': url, 'inLanguage': 'es', 'isPartOf': {'@id': url + '#webpage'},
              'mainEntity': [{'@type': 'Question', 'name': q['question'], 'acceptedAnswer': {'@type': 'Answer', 'text': q['answer']}} for q in faq]})
    s = set_graph(s, nodes)
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S); data = json.loads(m.group(1))
    for n in data['@graph']:  # complete the existing Person node
        if n.get('@id') != a['person_id']: continue
        n['url'] = url; n['description'] = d
        if a.get('photo'): n['image'] = BASE + a['photo']
        n['sameAs'] = list(dict.fromkeys((n.get('sameAs') or []) + [l['url'] for l in a.get('links') or [] if l and l.get('url')]))
        if a.get('knows_about') or a.get('topics'): n['knowsAbout'] = a.get('knows_about') or a['topics']
        if a.get('languages'): n['knowsLanguage'] = a.get('language_codes') or a['languages']
        if a.get('education'): n['alumniOf'] = [{'@type': 'EducationalOrganization', 'name': x} for x in dict.fromkeys(x['name'] for x in a['education'])]
    return s[:m.start(1)] + json.dumps(data, ensure_ascii=False, indent=2) + s[m.end(1):]


def add_menu(out):
    """Put "Blog" into the menu of every Spanish page. Runs only when there is at least one published article."""
    for d, _, files in os.walk(out):
        for fn in files:
            if not fn.endswith('.html'): continue
            p = os.path.join(d, fn); s = open(p, encoding='utf-8').read(); rel = os.path.relpath(p, out).replace(os.sep, '/')
            if not re.search(r'<html[^>]*lang="es', s): continue
            cur = ' aria-current="page"' if rel == 'blog/index.html' else ' aria-current="true"' if rel.startswith(('blog/', 'autor/')) else ''
            s2 = re.sub(r'(</details>)(<a href="https://agencias\.dzencamera\.com\.ar/")', lambda m: m.group(1) + '<a href="/blog/"%s>Blog</a>' % cur + m.group(2), s, 1)
            if s2 != s: open(p, 'w', encoding='utf-8').write(s2)


def write(out, rel, s):
    p = os.path.join(out, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, 'w', encoding='utf-8').write(s)


def webp(out):
    """Images in <img> are served as WebP: JPG and PNG files uploaded in the admin are converted here.
    Link previews (og:image) and the markup keep JPG, because some apps do not show WebP previews."""
    from PIL import Image, ImageOps
    local = lambda u: os.path.join(out, u.lstrip('/'))

    def to(u, ext, **kw):
        new = os.path.splitext(u)[0] + ext
        if not os.path.exists(local(new)):
            im = ImageOps.exif_transpose(Image.open(local(u)))
            im = im.convert('RGBA' if ext == '.webp' and (im.mode in ('RGBA', 'LA') or 'transparency' in im.info) else 'RGB')
            if im.width > 1600: im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
            im.save(local(new), **kw)
        return new

    def img(m):
        return m.group(1) + to(m.group(2), '.webp', quality=82, method=6) if os.path.exists(local(m.group(2))) else m.group(0)

    def og(m):
        return m.group(1) + to(m.group(2), '.jpg', quality=88) if os.path.exists(local(m.group(2))) else m.group(0)

    for d, _, files in os.walk(out):
        for fn in files:
            if not fn.endswith('.html'): continue
            p = os.path.join(d, fn); s = open(p, encoding='utf-8').read()
            s2 = re.sub(r'(<img\b[^>]*?\ssrc=")(/[^"/][^"]*\.(?:jpe?g|png))(?=")', img, s, flags=re.I)
            s2 = re.sub(r'(<meta (?:property|name)="(?:og|twitter):image" content="' + re.escape(BASE) + r')(/[^"]+\.webp)(?=")', og, s2)
            if s2 != s: open(p, 'w', encoding='utf-8').write(s2)


def sitemap(out, entries):
    p = os.path.join(out, 'sitemap.xml'); s = open(p, encoding='utf-8').read()
    add = ''.join('  <url>\n    <loc>%s</loc>\n    <lastmod>%s</lastmod>\n  </url>\n' % (u, d) for u, d in entries)
    open(p, 'w', encoding='utf-8').write(s.replace('</urlset>', add + '</urlset>'))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--out'); ap.add_argument('--check', action='store_true'); ap.add_argument('--preview', action='store_true'); a = ap.parse_args()
    rep = Report(); authors = load_authors(rep, a.preview); posts = load_posts(rep, authors, a.preview)
    for w in rep.warn: print('AVISO  ' + w)
    for e in rep.err: print('ERROR  ' + e)
    if rep.err:
        print('\n%d error(es): no se publica nada. Corregí el artículo y guardá de nuevo.' % len(rep.err)); sys.exit(1)
    print('OK: %d artículo(s), %d autor(es).' % (len(posts), len(authors)))
    if a.check or not a.out: return
    out = os.path.abspath(a.out)
    if os.path.exists(out): shutil.rmtree(out)
    shutil.copytree(ROOT, out, ignore=lambda d, names: [n for n in names if d == ROOT and n in SKIP])
    entries = []
    if posts:  # no published articles yet: the site goes out without the blog, author pages or menu item
        pages = {k for k in TOPICS if sum(p['topic'] == k for p in posts) >= MIN_TOPIC}
        new = lambda ps: max(p['updated'] for p in ps).isoformat()
        write(out, 'blog/index.html', build_index(posts, authors, pages)); entries.append((BASE + '/blog/', new(posts)))
        for k in TOPICS:
            if k not in pages: continue
            write(out, 'blog/tema/%s/index.html' % k, build_topic(k, posts, authors, pages))
            entries.append((BASE + '/blog/tema/%s/' % k, new([p for p in posts if p['topic'] == k])))
        for p in posts:
            write(out, 'blog/%s/index.html' % p['slug'], build_post(p, authors, pages)); entries.append((BASE + '/blog/%s/' % p['slug'], p['updated'].isoformat()))
        for au in authors.values():
            if not a.preview and 'publish' in au and not truthy(au['publish']): continue
            write(out, 'autor/%s/index.html' % au['slug'], build_author(au, posts))
            mine = [p for p in posts if p['author'] == au['slug']]
            entries.append((BASE + '/autor/%s/' % au['slug'], to_date(au['updated']).isoformat() if au.get('updated') else new(mine or posts)))
        add_menu(out)
    webp(out)
    sitemap(out, entries)
    if a.preview:
        for d, _, files in os.walk(out):
            for fn in files:
                if fn.endswith('.html'):
                    p = os.path.join(d, fn); h = open(p, encoding='utf-8').read()
                    open(p, 'w', encoding='utf-8').write(h.replace('<head>', '<head>\n<meta name="robots" content="noindex">', 1))
    print('Listo: %s' % out)


if __name__ == '__main__':
    main()
