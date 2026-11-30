# -*- coding: utf-8 -*-
"""Pentaho .prpt report actions, rendered in-process by the native engine."""
import base64
import logging
import os

import psycopg2.extensions

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import config

from ..native.model import UnsupportedFeature
from ..native.renderer import NativeRenderer

_logger = logging.getLogger(__name__)

# addons_path is a comma-separated string in older configs, a list in Odoo 19+
ADDONS_PATHS = config['addons_path']
if isinstance(ADDONS_PATHS, str):
    ADDONS_PATHS = ADDONS_PATHS.split(',')


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    report_type = fields.Selection(
        selection_add=[('pentaho', 'Pentaho Report')],
        ondelete={'pentaho': 'set default'},
    )
    pentaho_file = fields.Binary(string='Pentaho Report File (.prpt)')
    pentaho_filename = fields.Char(string='Filename')
    pentaho_report_output_type = fields.Selection(
        [('pdf', 'PDF')],
        string='Output Format',
        default='pdf',
    )
    pentaho_load_file = fields.Boolean(
        string='Load file from path',
        help='Load the .prpt file from the path in Filename, resolved '
             'against the addons path.',
    )
    pentaho_direct_print = fields.Boolean(
        string='Direct Print',
        default=False,
        help='Print the report directly in the browser without downloading.',
    )

    @api.onchange('report_type')
    def onchange_report_type(self):
        if self.report_type == 'pentaho':
            self.pentaho_report_output_type = 'pdf'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('report_type') == 'pentaho':
                vals['type'] = 'ir.actions.report'
        records = super().create(vals_list)
        records._load_pentaho_files()
        return records

    def write(self, vals):
        if vals.get('report_type') == 'pentaho':
            vals['type'] = 'ir.actions.report'
        res = super().write(vals)
        if not self.env.context.get('skip_load_file'):
            self._load_pentaho_files()
        return res

    # ── .prpt storage ───────────────────────────────────────

    def _load_pentaho_files(self):
        """Pull .prpt content from the addons path where 'Load file' is set."""
        for report in self.filtered(
                lambda r: r.report_type == 'pentaho' and r.pentaho_load_file):
            if not report.pentaho_filename:
                continue
            content = self._read_file_from_addons(report.pentaho_filename)
            if content:
                report.with_context(skip_load_file=True).write({
                    'pentaho_file': content,
                    'pentaho_load_file': False,
                    'pentaho_filename': os.path.basename(report.pentaho_filename),
                })
            else:
                _logger.error('Failed to load file %s for report %s',
                              report.pentaho_filename, report.name)

    def _read_file_from_addons(self, filename):
        """Read a module-relative file from the addons path, as a base64 str.

        Odoo 20's Binary fields reject ``bytes`` on write (they cannot tell raw
        from base64); a base64 ``str`` is still accepted.
        """
        for addons_path in ADDONS_PATHS:
            filepath = os.path.join(addons_path.strip(), filename)
            if os.path.exists(filepath):
                try:
                    with open(filepath, 'rb') as f:
                        return base64.b64encode(f.read()).decode()
                except OSError as e:
                    _logger.error('Error reading file %s: %s', filepath, e)
        _logger.warning('File %s not found in any addons path: %s',
                        filename, ADDONS_PATHS)
        return False

    def _pentaho_prpt_content(self):
        """The stored .prpt bytes, loading them from disk first if needed."""
        self.ensure_one()
        if self.pentaho_load_file and not self.pentaho_file:
            self._load_pentaho_files()
        if not self.pentaho_file:
            raise ValidationError(_(
                "No report file found for '%s'. Upload a .prpt file or check "
                "the file path.") % self.name)
        # Odoo 20: a Binary field reads as a BinaryValue holding the raw bytes
        return self.pentaho_file.content

    # ── rendering ───────────────────────────────────────────

    def _pentaho_parameters(self, res_ids, data):
        """Reserved parameters + the caller's variables, as the .prpt sees them."""
        variables = (data or {}).get('variables') or {}
        ids = res_ids or variables.get('ids') or self.env.context.get('active_ids') or []
        if isinstance(ids, int):
            ids = [ids]
        parameters = {
            'ids': list(ids),
            'user_id': self.env.uid,
            'user_name': self.env.user.name,
            'context_lang': self.env.context.get('lang', 'en_US'),
            'context_tz': self.env.context.get('tz', 'UTC'),
        }
        parameters.update(variables)
        return parameters

    def _pentaho_execute_query(self, sql, params):
        """Run one report query → list of dicts, NUMERIC values kept Decimal.

        Odoo casts NUMERIC to float on every cursor, which drops the column
        scale the Java engine prints (a numeric(…,2) text-field reads "30.00",
        not "30.0"). The query runs on a side cursor of the same connection —
        same transaction and snapshot — with psycopg2's stock Decimal cast,
        inside a savepoint so a bad query cannot poison the transaction.
        """
        cr = self.env.cr
        # HttpCase's TestCursor (12+) wraps the real cursor as `_cursor`
        cnx = getattr(cr, '_cnx', None) or getattr(getattr(cr, '_cursor', None), '_cnx', None)
        with cr.savepoint():
            if cnx is None:
                cr.execute(sql, params)
                return cr.dictfetchall()
            raw = cnx.cursor()
            try:
                psycopg2.extensions.register_type(psycopg2.extensions.DECIMAL, raw)
                raw.execute(sql, params)
                if raw.description is None:
                    return []
                columns = [col[0] for col in raw.description]
                return [dict(zip(columns, row)) for row in raw.fetchall()]
            finally:
                raw.close()

    def _render_pentaho_report(self, res_ids, data=None):
        """Render this .prpt report in-process → (report_bytes, output_type).

        The one place the native engine is invoked; both the JS entry point
        (render_report) and Odoo's generic report dispatch (_render_pentaho)
        funnel through here.
        """
        self.ensure_one()
        if self.report_type != 'pentaho':
            raise UserError(_('Report %s is not a Pentaho report') % self.report_name)

        output_type = ((data or {}).get('output_type')
                       or self.pentaho_report_output_type or 'pdf')
        try:
            rendered = NativeRenderer(self._pentaho_execute_query).render(
                self._pentaho_prpt_content(),
                self._pentaho_parameters(res_ids, data),
                output_type)
        except UnsupportedFeature as e:
            raise UserError(
                _('The Pentaho renderer cannot render this report: %s') % e)
        _logger.info('Pentaho renderer produced %d bytes (%s) for %s',
                     len(rendered), output_type, self.report_name)
        return rendered, output_type

    @api.model
    def _render_pentaho(self, report_ref, res_ids, data=None):
        """Odoo >= 16 generic dispatch: ir.actions.report._render() calls
        _render_<report_type>(report_ref, res_ids, data)."""
        report = self._get_report(report_ref)
        return report._render_pentaho_report(res_ids, data)

    def _pentaho_legacy_call(self, res_ids, data):
        """(report, res_ids, data) for a call in the Tomcat module's style.

        The Tomcat-era pentaho_reports (18.0/19.0.1.x) let client code call
        ``report.with_context(a={...}).render_report()`` with no arguments:
        ``a['report_name']`` names the report, ``a['context']['active_ids']``
        the records and ``a['datas']`` the data; without ``a`` the record the
        method is called on is the report. Client modules still do this
        (e.g. printing a certificate), so keep accepting it.
        """
        legacy = self.env.context.get('a')
        report = self.browse()
        if isinstance(legacy, dict):
            if legacy.get('report_name'):
                report = self.search([('report_name', '=', legacy['report_name']),
                                      ('report_type', '=', 'pentaho')], limit=1)
            active_ids = (legacy.get('context') or {}).get('active_ids')
            if active_ids:
                res_ids = active_ids
            if legacy.get('datas'):
                data = legacy['datas']
        if not report and len(self) == 1:
            report = self
        if isinstance(res_ids, int):
            res_ids = [res_ids]
        return report, list(res_ids or []), data or {}

    @api.model
    def render_report(self, report_id=None, res_ids=None, data=None):
        """UI entry point → (content_b64, output_type, filename, direct_print).

        Called over ORM by the JS action handler with the report id, the
        active record ids, and the action's ``data`` dict. Called with no
        report id, it reads the call the Tomcat module's way
        (``_pentaho_legacy_call``) and returns the same tuple.
        """
        if report_id is None:
            report, res_ids, data = self._pentaho_legacy_call(res_ids, data)
            report_id = report.id or 0
        report = self.browse(report_id).exists()
        if not report or report.report_type != 'pentaho':
            raise UserError(_('Report %s is not a Pentaho report') % report_id)
        content, output_type = report._render_pentaho_report(res_ids or [], data)

        filename = report.report_name
        custom = ((data or {}).get('variables') or {}).get('filename')
        if custom:
            # extension is re-added from output_type by the download controller
            filename = custom.rsplit('.', 1)[0] if '.' in custom else custom

        return (base64.b64encode(content).decode(), output_type,
                filename, report.pentaho_direct_print)
