"""Shared HTML parsing for browser results and observed HTTP responses."""
import re
from bs4 import BeautifulSoup
from src.config.selectors import RorSelectors

FIELDS = {
    'tenant': RorSelectors.TENANT, 'water_tax': RorSelectors.WATER_TAX,
    'rent': RorSelectors.RENT, 'cess': RorSelectors.CESS,
    'other_cess': RorSelectors.OTHER_CESS, 'description': RorSelectors.DESCRIPTION,
    'special_case': RorSelectors.SPECIAL_CASE, 'publication_date': RorSelectors.PUBLICATION_DATE,
    'tax_date': RorSelectors.TAX_DATE,
}
HEADER = re.compile(r'Plot\s*(?:No|Number)|ପ୍ଲଟ|କିସମ|ରକବା|Remarks|ମନ୍ତବ୍ୟ', re.I)
TOTAL = re.compile(r'\b(?:grand\s+)?total\b|ମୋଟ|ସର୍ବମୋଟ', re.I)
PLOT_SUMMARY = re.compile(r'^\d+\s+plots?$', re.I)


def is_junk_plot_row(values):
    """Return True for portal column-number header rows (7|8|9|1|0) and N plot(s) summary rows."""
    cells = [str(v).strip() if v is not None else '' for v in values[:5]]
    if len(cells) >= 5 and tuple(cells[:5]) == ('7', '8', '9', '1', '0'):
        return True
    return bool(cells and PLOT_SUMMARY.match(cells[0]))


def soup_html(html):
    return html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, 'lxml')


def option_snapshot(html, selector=RorSelectors.KHATIYAN):
    element = soup_html(html).select_one(selector)
    if element is None:
        raise ValueError('Khata dropdown is missing')
    result = []
    for i, option in enumerate(element.find_all('option', recursive=False)):
        value = option.get('value', '')
        text = option.get_text(' ', strip=True)
        if value.strip() and not re.search(r'^select\b|^--', text, re.I):
            result.append({'index': i, 'value': value, 'text': text})
    return result


def parse_ror(html):
    soup = soup_html(html)
    if soup.select_one(RorSelectors.TENANT) is None:
        raise ValueError('Response is not an RoR result')
    data = {name: element.get_text(' ', strip=True) if (element := soup.select_one(selector)) else '' for name, selector in FIELDS.items()}
    plots = []
    # Leaf tables only: parent layout tables must not duplicate nested rows.
    for table in soup.find_all('table'):
        if table.find('table') is not None:
            continue
        rows = [tr for tr in table.find_all('tr') if tr.find_parent('table') is table]
        header_seen = False
        for row in rows:
            cells = row.find_all(['td', 'th'], recursive=False)
            if not cells:
                continue
            values = [cell.get_text(' ', strip=True) for cell in cells]
            joined = ' '.join(values)
            if not header_seen:
                if len(values) >= 4 and HEADER.search(joined):
                    header_seen = True
                continue
            if len(values) < 4 or not values[0] or TOTAL.search(values[0]):
                continue
            if not re.search(r'[0-9୦-୯]', values[0]):
                continue
            # Four-column layouts have no separate Kisam Details column.
            if len(values) == 4:
                values.insert(2, '')
            if is_junk_plot_row(values):
                continue
            plots.append((values + [''] * 5)[:5])
    data['plots'] = plots
    identity = {}
    for field, suffixes in RorSelectors.RESULT_IDENTITY.items():
        for suffix in suffixes:
            el = soup.find(id=re.compile(re.escape(suffix) + '$', re.I))
            if el:
                identity[field] = el.get_text(' ', strip=True)
                break
    for cell in soup.find_all(['td', 'th']):
        if cell.find('table'):
            continue
        label = cell.get_text(' ', strip=True)
        for field, pattern in RorSelectors.RESULT_LABELS.items():
            if field not in identity and (match := re.match(pattern, label, re.I)):
                identity[field] = match.group(1).strip()
    data['displayed_identity'] = identity
    return data


def validate_identity(data, expected, require_displayed=False):
    displayed = data.get('displayed_identity', {})
    if require_displayed and any(key not in displayed for key in ('district', 'village', 'khata')):
        raise ValueError('Displayed record identity is unavailable; HTTP cannot be verified')
    for key, actual in displayed.items():
        if key in expected and re.sub(r'\s+', '', actual) != re.sub(r'\s+', '', expected[key]):
            raise ValueError(f'Displayed {key} does not match requested record')


def form_state(html):
    soup = soup_html(html)
    form = soup.find('form')
    if form is None:
        raise ValueError('ASP.NET form missing')
    fields = {}
    for el in form.find_all(['input', 'select', 'textarea']):
        name = el.get('name')
        if not name or el.has_attr('disabled'):
            continue
        if el.name == 'select':
            option = el.find('option', selected=True) or el.find('option')
            fields[name] = option.get('value', '') if option else ''
        elif el.name == 'textarea':
            fields[name] = el.get_text()
        elif el.get('type', '').lower() not in {'button', 'submit', 'image', 'reset'}:
            if el.get('type', '').lower() in {'radio', 'checkbox'} and not el.has_attr('checked'):
                continue
            fields[name] = el.get('value', '')
    return fields
