/* Fresko Today: phone-first daily screen. The Frappe server is the sole data, ACL and
 * workflow authority; this page only shows what it returns and sends the version the
 * user saw, so stale or out-of-role actions are refused server-side. */
frappe.pages['fresko-today'].on_page_load = function(wrapper) {
    var page = frappe.ui.make_app_page({parent: wrapper, title: __('Today'), single_column: true});
    fresko_today.mount(page);
};

frappe.pages['fresko-today'].on_page_show = function() {
    // Desk caches pages: reload live data on every visit.
    if (fresko_today.page) fresko_today.refresh();
};

var fresko_today = {
    page: null, generation: 0, tab: 'todo', statement: null,
    LOGO: '/assets/fresko_universe/images/fresko-universal-logo.png',
    DEBTOR_KEY: 'fresko_today_debtor',
    // Only simple checker steps are one-tap; everything else opens the full workspace.
    ONE_TAP: {
        verify_sale: {method: 'fresko_universe.commercial.verify_sale', key: 'sale_name', verb: 'Verify'},
        approve_sale: {method: 'fresko_universe.commercial.approve_sale', key: 'sale_name', verb: 'Approve'},
        verify_collection: {method: 'fresko_universe.money.verify_collection', key: 'collection_name', verb: 'Verify'},
        approve_collection: {method: 'fresko_universe.money.approve_collection', key: 'collection_name', verb: 'Approve'},
        verify_payment_allocation: {method: 'fresko_universe.money.verify_payment_allocation', key: 'allocation_name', verb: 'Verify'},
        approve_payment_allocation: {method: 'fresko_universe.money.approve_payment_allocation', key: 'allocation_name', verb: 'Approve'},
        verify_alias: {method: 'fresko_universe.commercial.verify_alias_mapping', key: 'mapping_name', verb: 'Verify'},
        approve_alias: {method: 'fresko_universe.commercial.approve_alias_mapping', key: 'mapping_name', verb: 'Approve'}
    },
    STATES: {
        SETTLED: ['Settled - bank cleared', 'good'],
        CLEARED: ['Cleared on slip - bank pending', 'ok'],
        BALANCE_DUE: ['Balance due', 'warn'],
        FULL_PENDING: ['Nothing received yet', 'bad'],
        RATES_PENDING: ['Rates pending', 'muted'],
        DEBTOR_UNKNOWN: ['Buyer not confirmed', 'muted'],
        SALE_NOT_APPROVED: ['Sale not approved yet', 'muted'],
        REVIEW_LEDGER_INCONSISTENT: ['Needs review', 'bad'],
        NO_SALES: ['No sales found', 'muted']
    },

    // ---- Pure helpers (unit-tested in scripts/test_today_ui.cjs) ----
    one_tap_request: function(action, item) {
        var spec = action && this.ONE_TAP[action.action];
        if (!spec || !action.allowed || !item || !item.document_name) return null;
        if (item.version === null || item.version === undefined || item.version === '') return null;
        var args = {expected_version: item.version};
        args[spec.key] = item.document_name;
        return {method: spec.method, args: args, verb: spec.verb};
    },
    todo_cards: function(feed) {
        var me = this, cards = [];
        ((feed && feed.sections) || []).forEach(function(section) {
            (section.items || []).forEach(function(item) {
                var actions = (item.actions || []).map(function(action) {
                    return {label: action.label || action.action, allowed: Boolean(action.allowed),
                            blocked_reason: action.blocked_reason || null,
                            request: me.one_tap_request(action, item)};
                });
                cards.push({section: section.title || '', title: item.human_title || item.document_name || '',
                            subtitle: item.subtitle || '', amount: item.amount_string || '',
                            reason: item.state_reason || '', actions: actions,
                            actionable: actions.some(function(a) { return a.allowed; })});
            });
        });
        // Things the user can act on now come first; order is otherwise the server's.
        return cards.filter(function(c) { return c.actionable; }).concat(cards.filter(function(c) { return !c.actionable; }));
    },
    state_label: function(state) {
        var entry = this.STATES[state];
        return entry ? entry[0] : (state || 'UNKNOWN');
    },
    state_tone: function(state) {
        var entry = this.STATES[state];
        return entry ? entry[1] : 'muted';
    },
    amount: function(value, currency) {
        // Exact text grouping (Indian style); never parse to a float, never show UNKNOWN as 0.
        if (value === null || value === undefined || value === '') return 'UNKNOWN';
        var text = String(value), sign = '';
        if (!/^-?\d+(\.\d+)?$/.test(text)) return text;
        if (text[0] === '-') { sign = '-'; text = text.slice(1); }
        var parts = text.split('.'), whole = parts[0], grouped = whole;
        if (whole.length > 3) {
            var head = whole.slice(0, -3), tail = whole.slice(-3);
            grouped = head.replace(/\B(?=(\d{2})+(?!\d))/g, ',') + ',' + tail;
        }
        var symbol = currency === 'INR' || !currency ? '\u20B9 ' : currency + ' ';
        return sign + symbol + grouped + (parts[1] !== undefined ? '.' + parts[1] : '');
    },
    statement_view: function(result) {
        var rows = (result && result.rows) || [];
        return {
            containers: rows.filter(function(r) { return r.row_type === 'CONTAINER'; }),
            totals: rows.filter(function(r) { return r.row_type === 'DEBTOR_GRAND_TOTAL'; }),
            empty: rows.length === 0 || rows.every(function(r) { return r.row_type === 'NO_SALES'; }),
            warnings: (result && result.warnings) || []
        };
    },

    // ---- Page ----
    _root: function() {
        var m = this.page ? this.page.main : null;
        if (!m) return document;
        return (m.jquery || m.get) ? (m[0] || m.get(0)) : m;
    },
    el: function(id) { return this._root().querySelector('#' + id); },
    make: function(tag, cls, text) {
        var node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text !== undefined && text !== null) node.textContent = text;
        return node;
    },
    can_see_money: function() {
        var caps = (frappe.boot && frappe.boot.fresko && frappe.boot.fresko.capabilities) || [];
        var roles = frappe.user_roles || [];
        return caps.indexOf('view_money') !== -1 || roles.indexOf('Fresko Accounts') !== -1 || roles.indexOf('Fresko Approver') !== -1;
    },
    mount: function(page) {
        var me = this; me.page = page;
        var root = me._root();
        root.replaceChildren();
        var shell = me.make('section', 'ft-root');
        shell.setAttribute('aria-label', 'Fresko today');
        var brand = me.make('header', 'ft-brand');
        var logo = me.make('img', 'ft-logo'); logo.src = me.LOGO; logo.alt = 'Fresko Universal';
        brand.append(logo, me.make('p', 'ft-hello', 'What needs you today'));
        var tabs = me.make('nav', 'ft-tabs'); tabs.setAttribute('role', 'tablist');
        [['todo', 'To do'], ['statement', 'SNS statement'], ['reports', 'Reports']].forEach(function(t) {
            if (t[0] === 'statement' && !me.can_see_money()) return;
            var b = me.make('button', 'ft-tab', t[1]); b.type = 'button'; b.id = 'ft-tab-' + t[0];
            b.setAttribute('role', 'tab');
            b.addEventListener('click', function() { me.show(t[0]); });
            tabs.append(b);
        });
        var status = me.make('p', 'ft-status'); status.id = 'ft-status'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
        var body = me.make('div', 'ft-body'); body.id = 'ft-body';
        shell.append(brand, tabs, status, body);
        root.append(shell);
        me.show('todo');
    },
    status: function(text) { var s = this.el('ft-status'); if (s) s.textContent = text || ''; },
    show: function(tab) {
        var me = this; me.tab = tab;
        ['todo', 'statement', 'reports'].forEach(function(t) {
            var b = me.el('ft-tab-' + t);
            if (b) { b.classList.toggle('active', t === tab); b.setAttribute('aria-selected', t === tab ? 'true' : 'false'); }
        });
        me.refresh();
    },
    refresh: function() {
        if (this.tab === 'statement') return this.load_statement_form();
        if (this.tab === 'reports') return this.render_reports();
        return this.load_todo();
    },
    call: function(method, args) {
        return Promise.resolve(frappe.call({method: method, args: args || {}})).then(function(reply) {
            if (reply && reply.exc) throw new Error('Unavailable');
            return reply && reply.message;
        });
    },

    // To do
    load_todo: function() {
        var me = this, seq = ++me.generation, body = me.el('ft-body');
        body.replaceChildren(me.make('p', 'ft-loading', 'Loading your list...'));
        me.status('');
        return me.call('fresko_universe.fresko_core.services.operator_service.get_operator_action_feed', {}).then(function(feed) {
            if (seq !== me.generation) return;
            me.render_todo(feed);
        }).catch(function() {
            if (seq === me.generation) body.replaceChildren(me.make('p', 'ft-empty', 'Could not load your list. Check your connection and tap Refresh.'));
        });
    },
    render_todo: function(feed) {
        var me = this, body = me.el('ft-body'), cards = me.todo_cards(feed);
        body.replaceChildren();
        var bar = me.make('div', 'ft-bar');
        var count = cards.filter(function(c) { return c.actionable; }).length;
        bar.append(me.make('strong', 'ft-count', count ? count + ' waiting for you' : 'Nothing waiting for you'));
        var refresh = me.make('button', 'btn btn-default btn-sm', 'Refresh'); refresh.type = 'button';
        refresh.addEventListener('click', function() { me.load_todo(); });
        bar.append(refresh);
        body.append(bar);
        if (feed && feed.truncated) body.append(me.make('p', 'ft-note', 'Showing the most recent items only. Open the full workspace for the rest.'));
        if (!cards.length) { body.append(me.make('p', 'ft-empty', 'All clear. New items appear here as they arrive.')); return; }
        cards.forEach(function(card) { body.append(me.todo_card(card)); });
    },
    todo_card: function(card) {
        var me = this, node = me.make('article', 'ft-card' + (card.actionable ? ' ft-act' : ''));
        node.append(me.make('p', 'ft-kicker', card.section));
        node.append(me.make('h3', 'ft-title', card.title));
        if (card.subtitle) node.append(me.make('p', 'ft-sub', card.subtitle));
        if (card.amount && card.amount !== '\u2014') node.append(me.make('p', 'ft-amount', card.amount));
        if (card.reason) node.append(me.make('p', 'ft-reason', card.reason));
        var row = me.make('div', 'ft-actions');
        card.actions.forEach(function(action) {
            if (action.request) {
                var b = me.make('button', 'btn btn-primary ft-big', action.request.verb); b.type = 'button';
                b.addEventListener('click', function() { me.confirm_action(card, action.request, b); });
                row.append(b);
            } else if (action.allowed) {
                var open = me.make('button', 'btn btn-default ft-big', 'Open'); open.type = 'button';
                open.addEventListener('click', function() { frappe.set_route('fresko-workspace'); });
                row.append(open);
            } else if (action.blocked_reason) {
                row.append(me.make('p', 'ft-blocked', action.blocked_reason));
            }
        });
        if (row.childNodes.length) node.append(row);
        return node;
    },
    confirm_action: function(card, request, button) {
        var me = this;
        frappe.confirm(request.verb + ': ' + card.title + '?', function() {
            button.disabled = true;
            me.call(request.method, request.args).then(function() {
                frappe.show_alert({message: request.verb + ' done', indicator: 'green'});
                me.load_todo();
            }).catch(function() {
                button.disabled = false;
                me.status('Not done. It may have changed or need another person. Tap Refresh.');
            });
        });
    },

    // SNS statement
    load_statement_form: function() {
        var me = this, body = me.el('ft-body'), seq = ++me.generation;
        me.status('');
        body.replaceChildren();
        var form = me.make('div', 'ft-form');
        var label = me.make('label', 'ft-label', 'Who owes us (for example SNS)');
        var input = me.make('input', 'form-control ft-input'); input.id = 'ft-debtor';
        input.setAttribute('list', 'ft-debtors'); input.autocomplete = 'off';
        try { input.value = localStorage.getItem(me.DEBTOR_KEY) || ''; } catch (e) {}
        var list = me.make('datalist'); list.id = 'ft-debtors';
        label.append(input);
        var show = me.make('button', 'btn btn-primary ft-big', 'Show statement'); show.type = 'button';
        show.addEventListener('click', function() { me.load_statement(input.value.trim()); });
        form.append(label, list, show);
        var out = me.make('div', 'ft-statement'); out.id = 'ft-statement';
        body.append(form, out);
        me.call('frappe.client.get_list', {doctype: 'Customer', fields: ['name', 'customer_name'], limit_page_length: 200, order_by: 'customer_name asc'}).then(function(rows) {
            if (seq !== me.generation) return;
            (rows || []).forEach(function(r) { var o = document.createElement('option'); o.value = r.name; o.label = r.customer_name || r.name; list.append(o); });
        }).catch(function() {});
        if (input.value) me.load_statement(input.value);
    },
    load_statement: function(debtor) {
        var me = this, out = me.el('ft-statement'), seq = ++me.generation;
        if (!debtor) { me.status('Choose who owes us first.'); return Promise.resolve(); }
        try { localStorage.setItem(me.DEBTOR_KEY, debtor); } catch (e) {}
        out.replaceChildren(me.make('p', 'ft-loading', 'Loading statement...'));
        return me.call('fresko_universe.reporting_engine.execute_debtor_master', {debtor: debtor}).then(function(result) {
            if (seq !== me.generation) return;
            if (!result || result.read_only !== true || result.debtor !== debtor) throw Error('Unexpected');
            me.statement = result;
            me.render_statement(result);
        }).catch(function() {
            if (seq === me.generation) out.replaceChildren(me.make('p', 'ft-empty', 'Statement could not be loaded. Nothing was changed.'));
        });
    },
    render_statement: function(result) {
        var me = this, out = me.el('ft-statement'), view = me.statement_view(result), cycles = {};
        out.replaceChildren();
        if (view.empty) { out.append(me.make('p', 'ft-empty', 'No sales found for ' + result.debtor + '.')); return; }
        view.totals.forEach(function(t) {
            var total = me.make('article', 'ft-card ft-total ft-tone-' + me.state_tone(t.statement_state));
            total.append(me.make('p', 'ft-kicker', 'Total across all containers'));
            total.append(me.make('p', 'ft-big-amount', me.amount(t.outstanding_amount, t.currency) + ' due'));
            total.append(me.make('p', 'ft-pill', me.state_label(t.statement_state)));
            total.append(me.figures(t));
            out.append(total);
        });
        var pdf = me.make('button', 'btn btn-primary ft-big', 'Download statement PDF'); pdf.type = 'button';
        pdf.addEventListener('click', function() { me.download_pdf(result.debtor, pdf, 'export_debtor_master_pdf'); });
        var payments = me.make('button', 'btn btn-default ft-big', 'Download payment sheet PDF'); payments.type = 'button';
        payments.addEventListener('click', function() { me.download_pdf(result.debtor, payments, 'export_payment_sheet_pdf'); });
        out.append(pdf, payments);
        view.containers.forEach(function(row) {
            var card = me.make('article', 'ft-card ft-tone-' + me.state_tone(row.statement_state));
            card.append(me.make('p', 'ft-kicker', 'Arrived ' + (row.arrival_date || 'date unknown')));
            card.append(me.make('h3', 'ft-title', row.container_no || row.container));
            card.append(me.make('p', 'ft-pill', me.state_label(row.statement_state)));
            card.append(me.figures(row));
            var cycle = me.make('p', 'ft-cycle', 'Cycle: loading...');
            var update = me.make('button', 'btn btn-default btn-sm', 'Update cycle'); update.type = 'button';
            update.addEventListener('click', function() { me.cycle_dialog(row.container, result.debtor); });
            card.append(cycle, update);
            cycles[row.container] = cycle;
            out.append(card);
        });
        view.warnings.forEach(function(w) { out.append(me.make('p', 'ft-note', w)); });
        me.load_cycles(result.debtor, cycles);
    },
    // Debtor cycle: rates asked -> sale sheet shared -> payment asked, plus queries.
    CYCLE_STEPS: [['RATES_ASKED', 'Rates asked'], ['SALE_SHEET_SHARED', 'Sale sheet shared'], ['PAYMENT_ASKED', 'Payment asked'],
                  ['QUERY_RAISED', 'They raised a query'], ['QUERY_RESOLVED', 'Query resolved']],
    QUERY_KINDS: [['QUANTITY', 'Quantity / boxes'], ['RATE', 'Rate'], ['PAYMENT', 'Payment'], ['EXPENSE', 'Expense'], ['OTHER', 'Other']],
    cycle_line: function(entry) {
        if (!entry) return 'Cycle: not started';
        var parts = this.CYCLE_STEPS.slice(0, 3).filter(function(s) { return entry.last && entry.last[s[0]]; })
            .map(function(s) { return s[1] + ' ' + String(entry.last[s[0]]).slice(0, 10); });
        var open = (entry.open_queries || []).length;
        if (open) parts.push(open + (open === 1 ? ' open query' : ' open queries'));
        return 'Cycle: ' + (parts.length ? parts.join(' \u00B7 ') : 'not started');
    },
    cycle_request: function(values, container, debtor, event_id) {
        var args = {container: container, customer: debtor, step: values.step, source_event_id: event_id};
        if (values.occurred_at) args.occurred_at = values.occurred_at;
        if (values.description) args.description = values.description;
        if (values.step === 'QUERY_RAISED') {
            args.query_kind = values.query_kind;
            if (values.query_amount) args.query_amount = values.query_amount;
        }
        if (values.step === 'QUERY_RESOLVED') {
            args.resolves = values.resolves;
            args.resolution_reference = values.resolution_reference;
        }
        return args;
    },
    load_cycles: function(debtor, cycles) {
        var me = this, seq = me.generation;
        me.cycles = {};
        return me.call('fresko_universe.cycle.get_debtor_cycle', {customer: debtor}).then(function(result) {
            if (seq !== me.generation) return;
            me.cycles = (result && result.containers) || {};
            Object.keys(cycles).forEach(function(name) { cycles[name].textContent = me.cycle_line(me.cycles[name]); });
        }).catch(function() {
            Object.keys(cycles).forEach(function(name) { cycles[name].textContent = 'Cycle: could not load'; });
        });
    },
    cycle_dialog: function(container, debtor) {
        var me = this, entry = (me.cycles || {})[container];
        var open = ((entry && entry.open_queries) || []).map(function(q) {
            return {value: q.query, label: q.kind + ': ' + q.description};
        });
        var steps = me.CYCLE_STEPS.filter(function(s) { return s[0] !== 'QUERY_RESOLVED' || open.length; })
            .map(function(s) { return {value: s[0], label: s[1]}; });
        var d = new frappe.ui.Dialog({
            title: 'Update cycle',
            fields: [
                {fieldname: 'step', label: 'What happened', fieldtype: 'Select', options: steps, reqd: 1, default: steps[0].value},
                {fieldname: 'occurred_at', label: 'When', fieldtype: 'Datetime', default: frappe.datetime.now_datetime()},
                {fieldname: 'query_kind', label: 'Query about', fieldtype: 'Select', depends_on: 'eval:doc.step==="QUERY_RAISED"',
                 mandatory_depends_on: 'eval:doc.step==="QUERY_RAISED"', options: me.QUERY_KINDS.map(function(k) { return {value: k[0], label: k[1]}; })},
                {fieldname: 'query_amount', label: 'Amount in question (optional)', fieldtype: 'Data', depends_on: 'eval:doc.step==="QUERY_RAISED"'},
                {fieldname: 'resolves', label: 'Which query', fieldtype: 'Select', options: open, depends_on: 'eval:doc.step==="QUERY_RESOLVED"',
                 mandatory_depends_on: 'eval:doc.step==="QUERY_RESOLVED"'},
                {fieldname: 'resolution_reference', label: 'How it was fixed (record or note)', fieldtype: 'Data',
                 depends_on: 'eval:doc.step==="QUERY_RESOLVED"', mandatory_depends_on: 'eval:doc.step==="QUERY_RESOLVED"'},
                {fieldname: 'description', label: 'Details', fieldtype: 'Small Text',
                 mandatory_depends_on: 'eval:doc.step==="QUERY_RAISED"'}
            ],
            primary_action_label: 'Save',
            primary_action: function(values) {
                me.call('fresko_universe.cycle.record_cycle_step', me.cycle_request(values, container, debtor, d.fresko_event_id)).then(function() {
                    d.hide();
                    frappe.show_alert({message: 'Cycle updated', indicator: 'green'});
                    me.load_statement(debtor);
                }).catch(function() { me.status('Not saved. Check the details and try again.'); });
            }
        });
        d.fresko_event_id = crypto.randomUUID();
        d.show();
        return d;
    },
    figures: function(row) {
        var me = this, list = me.make('dl', 'ft-figures');
        [['Sale value', row.gross_amount], ['Paid - bank cleared', row.bank_settled_amount],
         ['Paid - slip, bank pending', row.slip_allocated_amount], ['Cash received', row.cash_received_amount],
         ['Adjustments', row.noncash_adjustments], ['Still due', row.outstanding_amount]].forEach(function(f) {
            list.append(me.make('dt', null, f[0]), me.make('dd', f[1] === null || f[1] === undefined ? 'ft-unknown' : null, me.amount(f[1], row.currency)));
        });
        if (row.rates_pending_lines) list.append(me.make('dt', null, 'Lines waiting for rates'), me.make('dd', null, String(row.rates_pending_lines)));
        return list;
    },
    download_pdf: function(debtor, button, method) {
        var me = this;
        if (['export_debtor_master_pdf', 'export_payment_sheet_pdf'].indexOf(method) < 0) return Promise.resolve();
        button.disabled = true;
        me.status('Preparing PDF...');
        return me.call('fresko_universe.report_pdf.' + method, {debtor: debtor}).then(function(file) {
            if (!file || file.read_only !== true || file.mime_type !== 'application/pdf' || typeof file.content_base64 !== 'string') throw Error('Bad file');
            var raw = atob(file.content_base64), bytes = new Uint8Array(raw.length);
            for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
            var url = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
            var a = document.createElement('a'); a.href = url; a.download = file.filename;
            document.body.append(a); a.click(); a.remove();
            setTimeout(function() { URL.revokeObjectURL(url); }, 1000);
            me.status('PDF downloaded.');
        }).catch(function() {
            me.status('PDF could not be prepared. Nothing was changed.');
        }).finally(function() { button.disabled = false; });
    },

    // Reports
    render_reports: function() {
        var me = this, body = me.el('ft-body');
        ++me.generation;
        me.status('');
        body.replaceChildren();
        [['Container reports', 'Stock, sales, receivables and container statements, with PDF and CSV download.', 'fresko-reports'],
         ['Full workspace', 'Create sales, outwards and allocations.', 'fresko-workspace'],
         ['Money desk', 'Record receipts and allocate payments.', 'fresko-money']].forEach(function(link) {
            if (link[2] === 'fresko-money' && !me.can_see_money()) return;
            if (link[2] === 'fresko-reports' && !me.can_see_money()) return;
            var card = me.make('article', 'ft-card ft-link');
            card.append(me.make('h3', 'ft-title', link[0]), me.make('p', 'ft-sub', link[1]));
            var open = me.make('button', 'btn btn-default ft-big', 'Open'); open.type = 'button';
            open.addEventListener('click', function() { frappe.set_route(link[2]); });
            card.append(open);
            body.append(card);
        });
    }
};
