import frappe
import os
import json
from frappe.custom.doctype.custom_field.custom_field import create_custom_field


def after_install():
    """Create default KSA VAT Settings for Saudi companies on fresh installs."""
    make_custom_fields()
    ensure_setup_page()
    ensure_workspace()
    sync_accounting_workspace()

    for company in frappe.get_all(
        'Company',
        filters={'country': 'Saudi Arabia'},
        fields=['name', 'abbr']
    ):
        create_default_ksa_vat_setting(company.name, company.abbr)


def create_ksa_vat_setting(self, method):
    """
    On creation of first company. Creates KSA VAT Setting"""
    # Validating if this is the first company for Saudi Arab
    company_list = frappe.get_all('Company', {
        'country': 'Saudi Arabia'
    })

    ksa_vat_setting = frappe.get_all('KSA VAT Setting', {
        'company': self.name
    })

    if len(company_list) == 1 and len(ksa_vat_setting) == 0:
        make_custom_fields()
        create_default_ksa_vat_setting(self.name, self.abbr)


@frappe.whitelist()
def run_setup(company=None):
    make_custom_fields()

    if company:
        company_doc = frappe.get_doc('Company', company)
        create_default_ksa_vat_setting(company_doc.name, company_doc.abbr)
    else:
        for company_doc in frappe.get_all(
            'Company',
            filters={'country': 'Saudi Arabia'},
            fields=['name', 'abbr']
        ):
            create_default_ksa_vat_setting(company_doc.name, company_doc.abbr)

    frappe.db.commit()
    return get_setup_status(company)


@frappe.whitelist()
def get_setup_status(company=None):
    companies = frappe.get_all(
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
    default_tax_account = get_default_tax_account(company_doc.name, company_doc.abbr)
    setting_name = frappe.db.get_value('KSA VAT Setting', {'company': company_doc.name}, 'name')
    templates = []

    for row in get_setup_rows():
        item_tax_template = get_company_record_name(row['item_tax_template'], company_doc.abbr)
        templates.append({
            'title': row['title'],
            'item_tax_template': item_tax_template,
            'exists': frappe.db.exists('Item Tax Template', item_tax_template) is not None
        })

    return {
        'company': company_doc.name,
        'abbr': company_doc.abbr,
        'default_tax_account': default_tax_account,
        'setting': setting_name,
        'templates': templates
    }


def create_default_ksa_vat_setting(company, company_abbr):
    if frappe.db.exists('KSA VAT Setting', {'company': company}):
        return

    default_tax_account = get_default_tax_account(company, company_abbr)
    if not default_tax_account:
        return

    account_data = get_setup_data()

    ksa_vat_setting = frappe.get_doc({
        'doctype': 'KSA VAT Setting',
        'company': company
    })

    for data in account_data:
        if data['type'] == 'Sales Account':
            for row in data['accounts']:
                item_tax_template, account = get_setting_row_links(
                    row, company, company_abbr, default_tax_account
                )
                if not item_tax_template or not account:
                    continue

                ksa_vat_setting.append('ksa_vat_sales_accounts', {
                    'title': row['title'],
                    'item_tax_template': item_tax_template,
                    'account': account
                })

        elif data['type'] == 'Purchase Account':
            for row in data['accounts']:
                item_tax_template, account = get_setting_row_links(
                    row, company, company_abbr, default_tax_account
                )
                if not item_tax_template or not account:
                    continue

                ksa_vat_setting.append('ksa_vat_purchase_accounts', {
                    'title': row['title'],
                    'item_tax_template': item_tax_template,
                    'account': account
                })

    if not ksa_vat_setting.ksa_vat_sales_accounts and not ksa_vat_setting.ksa_vat_purchase_accounts:
        return

    ksa_vat_setting.save()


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
            if row['item_tax_template'] in seen:
                continue

            seen.add(row['item_tax_template'])
            rows.append(row)

    return rows


def get_setting_row_links(row, company, company_abbr, default_tax_account):
    item_tax_template = ensure_item_tax_template(row, company, company_abbr, default_tax_account)
    if not frappe.db.exists('Item Tax Template', item_tax_template):
        return None, None

    account = get_tax_account(item_tax_template, default_tax_account)
    if not frappe.db.exists('Account', account):
        return None, None

    return item_tax_template, account


def ensure_item_tax_template(row, company, company_abbr, default_tax_account):
    item_tax_template = get_company_record_name(row['item_tax_template'], company_abbr)
    if frappe.db.exists('Item Tax Template', item_tax_template):
        return item_tax_template

    tax_template = frappe.get_doc({
        'doctype': 'Item Tax Template',
        'title': row['item_tax_template'],
        'company': company,
        'taxes': [{
            'tax_type': default_tax_account,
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


def get_default_tax_account(company, company_abbr):
    # Resolve the "Duties and Taxes" group account (account_number is only
    # populated on the "Standard with Numbers" chart, so fall back to name).
    group_account = frappe.db.get_value('Account', {
        'company': company,
        'account_number': '2300',
        'account_name': 'Duties and Taxes'
    }, 'name')

    if not group_account:
        group_account = frappe.db.get_value('Account', {
            'company': company,
            'account_name': 'Duties and Taxes'
        }, 'name')

    if not group_account:
        group_account = frappe.db.get_value('Account', {
            'name': ['like', f'%Duties and Taxes%{company_abbr}'],
            'is_group': 1
        }, 'name')

    if not group_account:
        return None

    # "Duties and Taxes" is a group account, which cannot be used as a tax_type
    # in an Item Tax Template. Prefer an existing leaf account under it whose
    # type is acceptable for an Item Tax Template.
    allowed_types = ['Tax', 'Chargeable', 'Income Account', 'Expense Account',
                    'Expenses Included In Valuation']
    leaf_accounts = frappe.get_all('Account', filters={
        'company': company,
        'parent_account': group_account,
        'is_group': 0
    }, fields=['name', 'account_type'])
    for la in leaf_accounts:
        if la.account_type in allowed_types:
            return la.name

    # Fall back to a "VAT" account created earlier under this group (even if
    # its type needs correcting).
    vat_account = frappe.db.get_value('Account', {
        'company': company,
        'parent_account': group_account,
        'account_name': 'VAT',
        'is_group': 0
    }, 'name')
    if vat_account:
        # Ensure it has an acceptable type.
        frappe.db.set_value('Account', vat_account, 'account_type', 'Tax')
        return vat_account

    # No leaf account exists (e.g. on the plain "Standard" chart): create one.
    group_root_type, _ = frappe.db.get_value(
        'Account', group_account, ['root_type', 'account_type']
    )
    account = frappe.get_doc({
        'doctype': 'Account',
        'company': company,
        'account_name': 'VAT',
        'parent_account': group_account,
        'root_type': group_root_type or 'Liability',
        'report_type': 'Balance Sheet',
        'account_type': 'Tax',
        'is_group': 0,
    })
    account.flags.ignore_links = True
    account.flags.ignore_validate = True
    account.flags.ignore_mandatory = True
    account.insert(ignore_permissions=True, ignore_if_duplicate=True)
    return account.name


def get_tax_account(item_tax_template, fallback_account):
    tax_account = frappe.db.get_value(
        'Item Tax Template Detail',
        {'parent': item_tax_template},
        'tax_type'
    )

    if tax_account:
        return tax_account

    return fallback_account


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
