import calendar
import datetime
import gzip
import os.path, os
import re
from urllib.parse import quote, urlencode
import config
import i18n
from i18n import gettext as _
from api import Database
import flask
from markupsafe import Markup, escape
import logging

logger = logging.getLogger('pb')

def render_template(template, **context):
    text = flask.render_template(template, **context)
    return prettify_html(text)

def prettify_html(html):
    return ''.join(line + os.linesep for line in html.splitlines() if line.strip())

app = flask.Flask(__name__)
# let browsers cache the static files for a day instead of revalidating them on every page view
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400

# Twin in SpBot (github.com/euku/spbot, web/app.py): fix bugs in both.
@app.after_request
def compress_response(response):
    """
    Gzips text responses; the pages compress about 10-14 times smaller.
    """
    if (response.status_code != 200 or 'Content-Encoding' in response.headers
            or 'gzip' not in flask.request.headers.get('Accept-Encoding', '')
            or response.mimetype not in ('text/html', 'text/css', 'text/javascript', 'application/javascript',
                                         'application/json')):
        return response
    response.direct_passthrough = False
    data = response.get_data()
    if len(data) < 1000:
        return response
    response.set_data(gzip.compress(data, compresslevel=6))
    response.headers['Content-Encoding'] = 'gzip'
    response.vary.add('Accept-Encoding')
    return response

@app.after_request
def vary_by_language(response):
    """The pages depend on the browser language and the language cookie."""
    if response.mimetype == 'text/html':
        response.vary.add('Accept-Language')
        response.vary.add('Cookie')
    return response

def _url_without_forced_language():
    """The current path and query string, without the forcedlang parameter."""
    args = [(k, v) for k, v in flask.request.args.items(multi=True) if k != i18n.FORCE_PARAM]
    return flask.request.path + ('?' + urlencode(args) if args else '')

@app.context_processor
def inject_language():
    lang = i18n.current_language()
    here = _url_without_forced_language()
    return {'_': _, 'lang': lang, 'lang_dir': i18n.text_direction(lang),
            'here': here,
            'languages': [(code, flag, name) for code, (flag, name) in i18n.LANGUAGES.items()]}

@app.route('/lang', methods=['POST'])
def set_language():
    """
    Manual choice in the language menu, then back to the page it came from.
    The cookie is only stored if the choice differs from the browser language
    (otherwise an old cookie is removed).
    This is a form and not a link per language: crawlers followed the links, which were
    24 URLs per page and about half of all requests.
    """
    code = flask.request.form.get('lang')
    if code not in i18n.LANGUAGES:
        flask.abort(404)
    response = flask.redirect(i18n.local_url(flask.request.form.get('next')), code=303)
    if code == i18n.browser_language(flask.request):
        if i18n.COOKIE_NAME in flask.request.cookies:
            response.delete_cookie(i18n.COOKIE_NAME)
    else:
        response.set_cookie(i18n.COOKIE_NAME, code, max_age=i18n.COOKIE_MAX_AGE,
                            httponly=True, samesite='Lax')
    return response

@app.template_filter('format_date')
def format_date(date):
    if date is None:
        return ""
    return date.strftime("%Y-%m-%d")

@app.template_filter('format_time')
def format_time(time):
    if time is None:
        return ""
    return time.strftime("%H:%M")

@app.template_filter('format_boolean')
def format_boolean(boolean):
    return _('yes') if boolean else _('no')

LINK_RE = re.compile(r'\[\[([^\[\]|]+)(?:\|([^\[\]]*))?\]\]')

@app.template_filter('parse_comment')
def format_comment(comment):
    """
    Turns [[target]] and [[target|label]] into links to de.wikipedia.org.
    The comment is escaped first, so the result is safe to mark as HTML.
    The link target is unescaped again before it is URL-encoded.
    """
    def repl(m):
        target, label = m.group(1), m.group(2) or m.group(1)
        target = Markup(target).unescape().strip().replace(' ', '_')
        return '<a href="https://de.wikipedia.org/wiki/%s">%s</a>' % (quote(target, safe='/#'), label)
    return Markup(LINK_RE.sub(repl, str(escape(comment or ''))))

def get_db():
    """
    Opens the database connection on first use within a request.
    """
    if 'db' not in flask.g:
        flask.g.db = Database(use_replica=False)
    return flask.g.db

@app.teardown_request
def teardown_request(exception):
    db = flask.g.pop('db', None)
    if db is not None:
        db.close_connections()

@app.route('/')
def index():
    data = get_db().fetch_stats()
    # same count as get_confirmation_count(False, False), but taken from the hourly stats instead of a slow live query
    confirmation_count = data['confirmations']['totals'][0]
    confirmations_per_day = get_db().get_confirmations_per_day(confirmation_count)
    user_count = get_db().get_user_count(False, False)
    latest_confirmations = get_db().get_latest_confirmations(page=1, count=10)

    return render_template('index.html',
                           confirmation_count=confirmation_count,
                           confirmations_per_day=confirmations_per_day,
                           user_count=user_count,
                           latest_confirmations=latest_confirmations,
                           data=data)

@app.route('/about')
def about():
    return render_template('about.html')

@app.route('/confirmation/<int:user_id_one>/<int:user_id_two>')
def confirmation_users(user_id_one, user_id_two):
    u1 = get_db().get_user_by_id(user_id_one)
    u2 = get_db().get_user_by_id(user_id_two)
    # hidden users (who left the project) must not be shown; the answer is the same as for unknown
    # users, otherwise it would tell who was a participant
    if u1 is None or u2 is None or u1[3] or u2[3]:
        return render_template('confirmation.html', user_one=None, user_two=None), 404
    user_one = {'user_name': u1[0], 'user_id': u1[1], 'user_comment': u1[2], 'user_is_hidden': u1[3],
                'user_was_banned': u1[4], 'user_participates_since': u1[5], 'user_verified_since': u1[6] }
    user_two = {'user_name': u2[0], 'user_id': u2[1], 'user_comment': u2[2], 'user_is_hidden': u2[3],
                'user_was_banned': u2[4], 'user_participates_since': u2[5], 'user_verified_since': u2[6] }
    cf12 = get_db().get_confirmation(user_id_one, user_id_two)
    cf_one_two = {'cf_timestamp': cf12[0], 'cf_comment': cf12[1]} if cf12 is not None else None
    cf21 = get_db().get_confirmation(user_id_two, user_id_one)
    cf_two_one = {'cf_timestamp': cf21[0], 'cf_comment': cf21[1]} if cf21 is not None else None

    return render_template('confirmation.html', user_one=user_one, user_two=user_two,
                           cf_one_two=cf_one_two, cf_two_one=cf_two_one)

# 50 confirmations per page: room for 500,000 confirmations (2026: 105,000). Larger numbers gave
# HTTP 500 (OFFSET out of range) and expensive queries.
MAX_RECENT_PAGE = 10000

@app.route('/recent')
@app.route('/recent/<int:page>')
def recent_confirmations(page=1):
    if page < 1:
        flask.abort(400)
    if page > MAX_RECENT_PAGE:
        flask.abort(404)

    confirmations = get_db().get_latest_confirmations(page, count=50)
    return render_template('recent_changes.html', confirmations=confirmations, page=page)

@app.route('/user/name/<path:user_name>')
def user(user_name=None):
    user = get_db().get_user_dict_by_name(user_name)
    # hidden users (who left the project) must not be shown, see confirmation_users
    if user is None or user['hidden']:
        return render_template('user.html', user=None), 404

    confirmations_given = get_db().get_confirmations_by_user(user['id'], show_hidden_users=False)
    confirmations_received = get_db().get_confirmations_by_confirmed(user['id'], show_hidden_users=False)

    return render_template('user.html',
                           user=user,
                           home_wiki=get_db().get_home_wiki(user['id']),
                           confirmations_given=confirmations_given,
                           confirmations_received=confirmations_received)

RECENT_MONTHS = 6
# allowed values of the filters on /users ('' = all)
USER_FILTERS = {'verified': ('yes', 'no'), 'recent': ('received', 'given', 'any')}
NO_SUL = 'none'

def today():
    return datetime.date.today()

def months_before(day, months):
    """*day* minus *months* calendar months, as datetime at midnight (Aug 31 - 6 = Feb 28)."""
    month = day.month - months
    year = day.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    return datetime.datetime(year, month, min(day.day, calendar.monthrange(year, month)[1]))

def _user_filters(args):
    """The filters of /users from the query string; unknown values are ignored."""
    filters = {'name': args.get('name', '').strip(), 'homewiki': args.get('homewiki', '').strip()}
    for name, values in USER_FILTERS.items():
        value = args.get(name, '')
        filters[name] = value if value in values else ''
    return filters

def _user_matches(user, filters, since):
    if filters['name'] and filters['name'].casefold() not in user['name'].casefold():
        return False
    home_wiki = user['home_wiki']
    if filters['homewiki'] == NO_SUL:
        if home_wiki is None or home_wiki['sul']:
            return False
    elif filters['homewiki'] and (home_wiki is None or home_wiki['db'] != filters['homewiki']):
        return False
    if filters['verified'] and (user['verified_since'] is not None) != (filters['verified'] == 'yes'):
        return False
    received = user['last_taken'] is not None and user['last_taken'] >= since
    given = user['last_given'] is not None and user['last_given'] >= since
    if filters['recent'] == 'received' and not received:
        return False
    if filters['recent'] == 'given' and not given:
        return False
    if filters['recent'] == 'any' and not (received or given):
        return False
    return True

def _home_wiki_options(users, selected):
    """`(value, label, count)` for the home wiki filter, the most frequent first."""
    counts = {}
    for user in users:
        home_wiki = user['home_wiki']
        if home_wiki is not None:
            key = home_wiki['db'] if home_wiki['sul'] else NO_SUL
            if key:
                counts[key] = counts.get(key, 0) + 1
    if selected and selected not in counts:
        counts[selected] = 0
    labels = {NO_SUL: _('no_sul_long')}
    return [(key, labels.get(key, key), count)
            for key, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

@app.route('/users')
def users():
    all_users = get_db().get_user_list()
    filters = _user_filters(flask.request.args)
    since = months_before(today(), RECENT_MONTHS)
    users = [user for user in all_users if _user_matches(user, filters, since)]
    return render_template('users.html', users=users, total=len(all_users), filters=filters,
                           filtered=any(filters.values()), since=since, recent_months=RECENT_MONTHS,
                           home_wikis=_home_wiki_options(all_users, filters['homewiki']))

API_USER_COLUMNS = ['name', 'verified', 'homewiki', 'last_received', 'last_given']
API_MAX_AGE = 300  # seconds
MIN_CONFIRMATIONS = 3  # a participant may confirm others from this number of confirmations on

def _day(timestamp):
    return timestamp.strftime('%Y-%m-%d') if timestamp else None

def _api_home_wiki(home_wiki):
    """Database name of the SUL home wiki, NO_SUL without SUL account, `None` if not looked up yet."""
    if home_wiki is None:
        return None
    return home_wiki['db'] if home_wiki['sul'] else NO_SUL

@app.route('/api/users.json')
def api_users():
    """
    The visible participants for the filter of MediaWiki:Gadget-PB2.js on dewiki (same data
    as /users). One array per user, the order of the fields is given in `columns`.
    `?confirmed_by=<name>` adds `confirmed`: the names this user has confirmed (without deleted
    confirmations and hidden users), `null` if the user is unknown or hidden; and `me`, the status
    of this user for the gadget: `participant` (known, neither hidden nor banned) and
    `may_confirm` (participant with at least 3 confirmations, the same rule as the bot).
    The data is public, so every origin may read it (CORS).
    """
    db = get_db()
    data = {'columns': API_USER_COLUMNS,
            'users': [[user['name'], user['verified_since'] is not None, _api_home_wiki(user['home_wiki']),
                       _day(user['last_taken']), _day(user['last_given'])]
                      for user in db.get_user_list()]}
    confirmed_by = flask.request.args.get('confirmed_by', '').replace('_', ' ').strip()
    if confirmed_by:
        user = db.get_user_by_name(confirmed_by)
        data['confirmed_by'] = confirmed_by
        data['confirmed'] = None
        data['me'] = {'participant': False, 'may_confirm': False}
        # user: (name, id, comment, is_hidden, was_banned, ...); hidden users must not be shown
        if user is not None and not user[3]:
            data['confirmed'] = sorted(row[0] for row in db.get_confirmations_by_user(user[1], show_hidden_users=False)
                                       if not row[4])
            if not user[4]:
                data['me'] = {'participant': True,
                              'may_confirm': db.get_cf_count_by_confirmed(user[1]) >= MIN_CONFIRMATIONS}
    response = flask.jsonify(data)
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.cache_control.public = True
    response.cache_control.max_age = API_MAX_AGE
    return response

@app.route('/sql-dumps')
def sql_dumps():
    files_list = _scan_dir(config.sql_dump_folder)
    return render_template('sql-dumps.html', files_list=files_list)

@app.route('/sql-dump-file/<file_name>')
def sql_dump_file(file_name):
    if not re.fullmatch(re.compile(r"wppb\-20\d\d-\d\d-\d\d\.sql\.bz2(\.enc)?"), file_name):
        return flask.abort(400)
    try:
        return flask.send_from_directory(config.sql_dump_folder, file_name, as_attachment=True)
    except FileNotFoundError:
        flask.abort(404)

def _scan_dir(root_dir: str):
    result = []
    walk_result = os.walk(root_dir)
    walk_result = sorted(walk_result, reverse=True)
    for root, dirs, files in walk_result:
        sorted_files = sorted(files)
        for file in sorted_files:
            if file.endswith(('.sql.bz2', '.sql.bz2.enc', '.sql')):
                file_path = os.path.join(root, file)
                file_size = os.path.getsize(file_path)
                result.append([file, file_size])
    return result

import admin
admin.init_app(app)

if __name__ == "__main__":
    # only for local tests, the webservice runs the app via uwsgi
    app.run(debug = True, threaded = True, host='127.0.0.1', port=8080, use_reloader=True)
