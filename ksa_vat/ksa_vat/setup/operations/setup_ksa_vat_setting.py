import frappe
import os
import json
from frappe.custom.doctype.custom_field.custom_field import create_custom_field


def after_install():
    """Install the VAT workspace and invoice QR field."""
    make_custom_fields()
    ensure_setup_page()
    ensure_workspace()
    sync_accounting_workspace()

@frappe.whitelist(methods=['POST'])
def run_setup(company, accounts):
    frappe.only_for('System Manager')
    doc = frappe.get_doc('Company', company)
    doc.check_permission('write')
    if doc.country != 'Saudi Arabia':
        frappe.throw(frappe._('Select a Saudi Arabia company.'))

    frappe.db.get_value('Company', company, 'name', for_update=True)
    if not frappe.db.exists('KSA VAT Setting', {'company': company}):
        create_default_ksa_vat_setting(company, doc.abbr, frappe.parse_json(accounts))
    return get_setup_status(company)


@frappe.whitelist()
def get_setup_status(company=None):
    frappe.only_for(['System Manager', 'Accounts Manager'])
    companies = frappe.get_list(
        'Company',
        filters={'country': 'Saudi Arabia'},
        fields=['name', 'abbr']
    )

    if company:
        companies = [company_doc for company_doc in companies if company_doc.name == company]

    return {
        'companies': [get_company_setup_status(company_doc) for company_doc in companies],
        'qr_code_field': frappe.db.exists('Custom Field', 'Sales Invoice-qr_code') is not None,
        'workspace': frappe.db.exists('Workspace', 'KSA VAT') is not None,
        'workspace_content': frappe.db.get_value('Workspace', 'KSA VAT', 'content')
    }


def get_company_setup_status(company_doc):
    setting_name = frappe.db.get_value('KSA VAT Setting', {'company': company_doc.name}, 'name')
    templates = []

    for row in get_setup_rows():
        item_tax_template = get_company_record_name(row['item_tax_template'], company_doc.abbr)
        account = resolve_template_account(row, company_doc.name, item_tax_template)
        templates.append({
            'title': row['title'],
            'item_tax_template': item_tax_template,
            'account': account,
            'expected_account': row['account'],
            'template_title': row['item_tax_template'],
            'required': row['tax_rate'] == 15,
            'exists': bool(account and frappe.db.exists('Item Tax Template', item_tax_template))
        })

    return {
        'company': company_doc.name,
        'abbr': company_doc.abbr,
        'accounts_ready': bool(setting_name),
        'setting': setting_name,
        'templates': templates
    }


def create_default_ksa_vat_setting(company, company_abbr, accounts):
    if not isinstance(accounts, dict):
        frappe.throw(frappe._('Select VAT posting accounts.'))

    setting = frappe.get_doc({'doctype': 'KSA VAT Setting', 'company': company})
    setting.check_permission('create')
    account_filters = {'company': company, 'is_group': 0, 'disabled': 0, 'account_type': 'Tax'}

    for row in get_setup_rows():
        title = row['item_tax_template']
        account = accounts.get(title)
        if not account and row['tax_rate'] != 15:
            continue
        if not isinstance(account, str) or not frappe.db.exists(
            'Account', {**account_filters, 'name': account}
        ):
            frappe.throw(frappe._('Select a valid VAT posting account for {0}.').format(row['title']))

        template = get_company_record_name(title, company_abbr)
        if frappe.db.exists('Item Tax Template', template):
            if resolve_template_account(row, company, template) != account:
                frappe.throw(frappe._('Review existing Item Tax Template {0}.').format(template))

    for data in get_setup_data():
        fieldname = {
            'Sales Account': 'ksa_vat_sales_accounts',
            'Purchase Account': 'ksa_vat_purchase_accounts',
        }[data['type']]
        for row in data['accounts']:
            title = row['item_tax_template']
            if title == 'KSA Excise 50%' or not accounts.get(title):
                continue
            account = accounts[title]
            setting.append(fieldname, {
                'title': row['title'],
                'item_tax_template': ensure_item_tax_template(row, company, company_abbr, account),
                'account': account,
            })

    setting.insert()


def get_company_record_name(record_name, company_abbr):
    return f'{record_name} - {company_abbr}'


def get_setup_data():
    file_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'ksa_vat_settings.json')
    with open(file_path, 'r') as json_file:
        return json.load(json_file)


def get_setup_rows():
    rows = []
    seen = set()
    for data in get_setup_data():
        for row in data['accounts']:
            if row['item_tax_template'] == 'KSA Excise 50%' or row['item_tax_template'] in seen:
                continue

            seen.add(row['item_tax_template'])
            rows.append(row)

    return rows


def ensure_item_tax_template(row, company, company_abbr, account):
    item_tax_template = get_company_record_name(row['item_tax_template'], company_abbr)
    if frappe.db.exists('Item Tax Template', item_tax_template):
        return item_tax_template

    tax_template = frappe.get_doc({
        'doctype': 'Item Tax Template',
        'title': row['item_tax_template'],
        'company': company,
        'taxes': [{
            'tax_type': account,
            'tax_rate': row.get('tax_rate', 0)
        }]
    })

    set_zatca_tax_category(tax_template, row.get('zatca_tax_category'))
    tax_template.insert(ignore_permissions=True)
    return tax_template.name


def set_zatca_tax_category(tax_template, tax_category):
    if not tax_category:
        return

    meta = frappe.get_meta('Item Tax Template')
    if meta.has_field('zatca_tax_category'):
        tax_template.zatca_tax_category = tax_category


def resolve_template_account(row, company, template_name):
    eligible_accounts = {
        'company': company,
        'is_group': 0,
        'disabled': 0,
        'account_type': 'Tax',
    }

    if frappe.db.exists('Item Tax Template', template_name):
        template = frappe.get_doc('Item Tax Template', template_name)
        if template.company != company or template.disabled or len(template.taxes) != 1:
            return None

        if template.taxes[0].tax_rate != row['tax_rate']:
            return None
        account = template.taxes[0].tax_type
        return account if frappe.db.exists('Account', {**eligible_accounts, 'name': account}) else None

    accounts = frappe.get_all(
        'Account',
        filters={**eligible_accounts, 'account_name': row['account']},
        pluck='name',
        limit_page_length=2,
    )
    return accounts[0] if len(accounts) == 1 else None


def ensure_workspace():
    workspace_path = os.path.join(
        os.path.dirname(__file__), '..', '..', 'workspace', 'ksa_vat', 'ksa_vat.json'
    )
    ensure_standard_doc(workspace_path)


def sync_accounting_workspace():
    if not frappe.db.exists('Workspace', 'Accounting'):
        return

    accounting = frappe.get_doc('Workspace', 'Accounting')
    remove_missing_workspace_links(accounting)
    content = json.loads(accounting.content or '[]')
    content_ids = {row.get('id') for row in content}

    ksa_vat_content = [
        {'id': 'ksa_vat_header', 'type': 'header', 'data': {'text': 'KSA VAT', 'level': 4, 'col': 12}},
        {'id': 'ksa_vat_setup', 'type': 'shortcut', 'data': {'shortcut_name': 'KSA VAT Setup Wizard', 'col': 3}},
        {'id': 'ksa_vat_report', 'type': 'shortcut', 'data': {'shortcut_name': 'KSA VAT Report', 'col': 3}},
        {'id': 'ksa_vat_setting', 'type': 'shortcut', 'data': {'shortcut_name': 'KSA VAT Setting', 'col': 3}},
        {
            'id': 'ksa_vat_item_tax_template',
            'type': 'shortcut',
            'data': {'shortcut_name': 'Item Tax Template', 'col': 3}
        }
    ]

    for row in ksa_vat_content:
        if row['id'] not in content_ids:
            content.append(row)

    accounting.content = json.dumps(content)

    ensure_workspace_shortcut(accounting, 'KSA VAT Setup Wizard', 'Page', 'ksa-vat-setup', 'Blue')
    ensure_workspace_shortcut(accounting, 'KSA VAT Report', 'Report', 'KSA VAT', 'Green')
    ensure_workspace_shortcut(accounting, 'KSA VAT Setting', 'DocType', 'KSA VAT Setting', 'Orange', 'List')
    ensure_workspace_shortcut(accounting, 'Item Tax Template', 'DocType', 'Item Tax Template', 'Purple', 'List')

    accounting.flags.ignore_version = True
    accounting.save(ignore_permissions=True)


def remove_missing_workspace_links(workspace):
    for link in list(workspace.get('links') or []):
        if not is_valid_workspace_link(link.get('link_type'), link.get('link_to')):
            workspace.remove(link)

    for shortcut in list(workspace.get('shortcuts') or []):
        if not is_valid_workspace_link(shortcut.get('type'), shortcut.get('link_to')):
            workspace.remove(shortcut)


def is_valid_workspace_link(link_type, link_to):
    if not link_to or link_type not in ('DocType', 'Page', 'Report'):
        return True

    target_doctype = {
        'DocType': 'DocType',
        'Page': 'Page',
        'Report': 'Report',
    }.get(link_type)

    return frappe.db.exists(target_doctype, link_to)


def ensure_workspace_shortcut(workspace, label, shortcut_type, link_to, color, doc_view=''):
    if not is_valid_workspace_link(shortcut_type, link_to):
        return

    for shortcut in workspace.shortcuts:
        if shortcut.label == label:
            shortcut.type = shortcut_type
            shortcut.link_to = link_to
            shortcut.color = color
            shortcut.doc_view = doc_view
            return

    workspace.append('shortcuts', {
        'label': label,
        'type': shortcut_type,
        'link_to': link_to,
        'color': color,
        'doc_view': doc_view
    })


def ensure_setup_page():
    page_path = os.path.join(
        os.path.dirname(__file__), '..', '..', 'page', 'ksa_vat_setup', 'ksa_vat_setup.json'
    )
    ensure_standard_doc(page_path)


def ensure_standard_doc(file_path):
    with open(file_path, 'r') as doc_file:
        doc_data = json.load(doc_file)

    if doc_data['doctype'] == 'Workspace' and not doc_data.get('title'):
        doc_data['title'] = doc_data.get('label') or doc_data['name']

    if doc_data['doctype'] == 'Workspace' and not doc_data.get('content'):
        doc_data['content'] = '[]'

    existing_doc = frappe.db.exists(doc_data['doctype'], doc_data['name'])
    if existing_doc:
        doc = frappe.get_doc(doc_data['doctype'], existing_doc)
        doc.update(doc_data)
        doc.flags.ignore_version = True
        doc.save(ignore_permissions=True)
    else:
        frappe.get_doc(doc_data).insert(ignore_permissions=True)

def make_custom_fields():
    if frappe.db.exists('Custom Field', 'Sales Invoice-qr_code'):
        return

    qr_code_field = dict(
        fieldname='qr_code', 
        label='QR Code', 
        fieldtype='Attach Image', 
        read_only=1, no_copy=1, hidden=1)
    
    create_custom_field('Sales Invoice', qr_code_field)
