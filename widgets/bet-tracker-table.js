/*
 * Improves the Bets table on the settings page: new bets go to the top, and settled bets
 * are locked until you unlock them, Period offers only what the league plays, and a box
 * for the other team appears on overs and unders. It also warns before a save that would
 * undo what another program changed through the API since the page was opened.
 *
 * LEDMatrix draws the table itself. This only moves rows and marks them read-only, so
 * without it the table still works and saves. Nothing is ever disabled: a disabled field
 * is not sent on save, which would empty it.
 */
(function () {
    'use strict';
    const registry = window.LEDMatrixWidgets;
    if (!registry) return;

    const HELP = 'New bets go to the top. Settled bets are locked; use the lock button on a row to correct one.';

    const GAME_TOTALS = ['over', 'under'];

    // -- which rows are settled ---------------------------------------------------

    const number = (value) => {
        if (value === null || value === undefined || value === '') return null;
        const parsed = Number(value);
        return Number.isFinite(parsed) ? parsed : null;
    };

    // The same row in the form and in the history file must give the same text.
    const keyOf = (bet) => JSON.stringify([
        bet.league || 'nfl', bet.day || '', String(bet.team || '').trim().toLowerCase(),
        String(bet.opponent || '').trim().toLowerCase(),
        bet.game_number || 1, bet.period || 'game', bet.bet_type || 'moneyline', number(bet.line), number(bet.odds),
        number(bet.stake), number(bet.payout), Boolean(bet.bonus), bet.result || 'auto'
    ]);

    function readRow(row) {
        const values = {};
        row.querySelectorAll('input[name], select[name]').forEach((field) => {
            values[field.name.replace(/^.*\.\d+\./, '')] = field.value;
        });
        // As the plugin reads them: the other team counts only on a game total.
        let team = (values.team || '').trim();
        let opponent = GAME_TOTALS.includes(values.bet_type) ? (values.opponent || '').trim() : '';
        if (!team) [team, opponent] = [opponent, ''];
        return {
            league: values.league, day: values.game_date, team: team, opponent: opponent,
            game_number: number(values.game_number), period: values.period, bet_type: values.bet_type,
            line: values.line, odds: values.odds, stake: values.stake, payout: values.payout,
            bonus: /^(true|1)$/i.test(values.bonus_bet || ''), result: values.result
        };
    }

    async function settledRows(pluginId) {
        try {
            const answer = await fetch(
                `/assets/plugins/${encodeURIComponent(pluginId)}/uploads/history.json`,
                {cache: 'no-store'});
            if (!answer.ok) return new Set();
            const history = await answer.json();
            const settled = new Set();
            history.bets.filter((bet) => bet.in_table && bet.result)
                .forEach((bet) => bet.rows.forEach((row) => settled.add(keyOf(row))));
            return settled;
        } catch (error) {
            return new Set();  // no history yet: nothing to lock
        }
    }

    // -- locking ------------------------------------------------------------------

    const fieldsOf = (row) => row.querySelectorAll('td:not(.array-table-advanced-data) input[name], select[name]');
    const refuse = (event) => {
        if (event.key !== 'Tab') event.preventDefault();
    };

    function setLocked(row, locked) {
        row.toggleAttribute('data-locked', locked);
        fieldsOf(row).forEach((field) => {
            field.style.opacity = locked ? '0.55' : '';
            if (field.tagName === 'SELECT') {  // a select has no read-only state
                field.style.pointerEvents = locked ? 'none' : '';
                field.setAttribute('aria-disabled', String(locked));
                field[locked ? 'addEventListener' : 'removeEventListener']('keydown', refuse);
            } else {
                field.readOnly = locked;
            }
        });
        const more = row.querySelector('button .fa-sliders-h');
        if (more) more.parentElement.style.display = locked ? 'none' : '';
    }

    function lock(row) {
        setLocked(row, true);
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'text-gray-500 hover:text-gray-700 px-2 py-1 ml-1';
        button.title = 'Settled. Unlock to correct this bet';
        button.setAttribute('aria-label', button.title);
        button.innerHTML = '<i class="fas fa-lock" aria-hidden="true"></i>';
        button.addEventListener('click', () => {
            setLocked(row, false);
            button.remove();
            const first = fieldsOf(row)[0];
            if (first) first.focus();
        });
        row.querySelector('button')
            .insertAdjacentElement('afterend', button);
    }

    // -- periods the league plays -------------------------------------------------

    function offerPeriods(row, periods) {
        const league = row.querySelector('select[name$=".league"]');
        const period = row.querySelector('select[name$=".period"]');
        const played = league && periods[league.value];
        if (!period || !played) return;
        Array.from(period.options).forEach((option) => {
            // Never disable the chosen one: it would not be sent on save.
            const show = option.value === 'game' || option.selected || played.includes(option.value);
            option.hidden = option.disabled = !show;
        });
    }

    // -- both teams for a game total -----------------------------------------------

    function offerOpponent(row) {
        const type = row.querySelector('select[name$=".bet_type"]');
        const opponent = row.querySelector('input[name$=".opponent"]');
        if (!type || !opponent) return;
        // Hidden, not removed: it is still sent on save, and the column keeps its width.
        opponent.style.visibility = GAME_TOTALS.includes(type.value) ? '' : 'hidden';
    }

    // -- new rows on top ----------------------------------------------------------

    const rowsOf = (body) => Array.from(body.querySelectorAll('.array-table-row'));

    // The save goes by the number in each field's name, not by the order on the page.
    function renumber(body) {
        rowsOf(body).forEach((row, index) => {
            row.setAttribute('data-index', index);
            row.querySelectorAll('input[name], select[name]').forEach((field) => {
                field.name = field.name.replace(/\.\d+\./, `.${index}.`);
            });
            row.querySelectorAll('[aria-label]').forEach((item) => {
                item.setAttribute('aria-label',
                    item.getAttribute('aria-label').replace(/row \d+$/, `row ${index + 1}`));
            });
        });
    }

    function watch(body, periods) {
        const known = new WeakSet(rowsOf(body));
        new MutationObserver((changes) => {
            const fresh = rowsOf(body).filter((row) => !known.has(row));
            fresh.forEach((row) => {
                known.add(row);
                offerPeriods(row, periods);
                offerOpponent(row);
            });
            const removed = changes.some((change) => change.removedNodes.length);
            // One row added at the end is the Add button. Anything else, such as a table
            // that was filled again, keeps its order.
            if (fresh.length !== 1 || removed || body.lastElementChild !== fresh[0]) return;
            body.prepend(fresh[0]);
            renumber(body);
            const first = fieldsOf(fresh[0])[0];
            if (first) first.focus();
        }).observe(body, {childList: true});
    }

    // -- bets changed by another program -------------------------------------------

    // The save sends the whole table as this page knows it, so it would drop a bet that
    // was added through the API in the meantime, and bring back one that was removed.

    async function savedRefs(pluginId) {
        try {
            const answer = await fetch(
                `/api/v3/plugins/config?plugin_id=${encodeURIComponent(pluginId)}`,
                {cache: 'no-store'});
            if (!answer.ok) return null;
            const config = (await answer.json()).data || {};
            return new Set((config.bets || []).map((bet) => bet.ref).filter(Boolean));
        } catch (error) {
            return null;  // can't tell, so don't get in the way
        }
    }

    const refsOnPage = (body) => new Set(Array.from(
        body.querySelectorAll('input[name$=".ref"]')).map((field) => field.value).filter(Boolean));

    function guardSave(form, body, pluginId) {
        let known = refsOnPage(body);
        form.addEventListener('htmx:confirm', (event) => {
            if (event.target !== form) return;
            event.preventDefault();
            savedRefs(pluginId).then((saved) => {
                const added = saved ? [...saved].filter((ref) => !known.has(ref)).length : 0;
                const removed = saved ? [...known].filter((ref) => !saved.has(ref)).length : 0;
                if ((added || removed) && !window.confirm(
                    `Another program changed your bets since you opened this page (${added} added, `
                    + `${removed} removed). Saving now undoes that. To keep its changes, press `
                    + 'Cancel and reload the page.\n\nSave anyway?')) return;
                event.detail.issueRequest(true);
            });
        });
        form.addEventListener('htmx:afterRequest', (event) => {
            if (event.target === form && event.detail.successful) known = refsOnPage(body);
        });
    }

    registry.register('bet-tracker-table', {
        name: 'Bet list helper',
        version: '1.0.0',

        render: function (container, config, value, options) {
            const field = document.createElement('input');
            field.type = 'hidden';
            field.name = options.name || 'bets_table';
            field.value = value || '';
            const help = document.createElement('p');
            help.className = 'text-sm text-gray-500';
            help.textContent = HELP;
            container.replaceChildren(field, help);

            const scope = container.closest('form') || document;
            const table = scope.querySelector('.array-table-container[data-full-key="bets"]');
            const body = table && table.querySelector('tbody');
            if (!body || body.hasAttribute('data-bet-tracker')) return;
            body.setAttribute('data-bet-tracker', '');

            const add = table.querySelector('button[onclick^="addArrayTableRow"]');
            if (add) {  // next to where the new row appears
                add.style.marginBottom = '0.75rem';
                table.prepend(add);
            }
            const periods = (config['x-widget-config'] || {}).periods || {};
            rowsOf(body).forEach((row) => {
                offerPeriods(row, periods);
                offerOpponent(row);
            });
            body.addEventListener('change', (event) => {
                if (event.target.matches('select')) {
                    offerPeriods(event.target.closest('tr'), periods);
                    offerOpponent(event.target.closest('tr'));
                }
            });
            watch(body, periods);
            if (scope !== document) guardSave(scope, body, table.dataset.pluginId || 'bet-tracker');
            settledRows(table.dataset.pluginId || 'bet-tracker').then((settled) => {
                rowsOf(body).forEach((row) => {
                    if (settled.has(keyOf(readRow(row)))) lock(row);
                });
            });
        },

        getValue: () => '',
        setValue: () => {}
    });
})();
