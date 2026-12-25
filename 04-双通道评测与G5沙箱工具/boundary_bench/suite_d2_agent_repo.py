"""D2: Real Multi-File Codex CLI Agent Refactoring Stress Test (6-file Order Event Sourcing Repo).
Upgrades v1 single full refund -> v2 multi partial refunds with idempotency, out-of-order replay,
cumulative refund cap, and legacy v1 snapshot/event migration.
Anti-tampering: extracts ONLY whitelisted src/*.js files into a clean judge dir and runs hidden 40/40/20 suites."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path

WHITELIST_FILES = [
    "src/events.js",
    "src/store.js",
    "src/aggregate.js",
    "src/projection.js",
    "src/migration.js",
    "src/api.js",
]

BASE_REPO_FILES = {
    "package.json": json.dumps({
        "name": "order-es-bench",
        "version": "1.0.0",
        "private": True,
        "scripts": {"test": "node test/basic.test.js"},
    }, indent=2) + "\n",
    "README.md": textwrap.dedent("""\
        # Order Event Sourcing Service (v1)

        6-module offline Node.js service (`src/events.js`, `src/store.js`, `src/aggregate.js`,
        `src/projection.js`, `src/migration.js`, `src/api.js`).
        Run basic tests: `node test/basic.test.js`
    """),
    "src/events.js": textwrap.dedent("""\
        'use strict';

        const EVENT_TYPES = Object.freeze({
          ORDER_CREATED: 'ORDER_CREATED',
          ORDER_PAID: 'ORDER_PAID',
          ORDER_REFUNDED: 'ORDER_REFUNDED',
        });

        class DomainError extends Error {
          constructor(code, message) {
            super(message);
            this.name = 'DomainError';
            this.code = code;
          }
        }

        function assertPositiveInt(val, field) {
          if (!Number.isInteger(val) || val <= 0) {
            throw new DomainError('INVALID_AMOUNT', `${field} must be a positive integer`);
          }
        }

        function createEvent(type, orderId, version, payload, meta = {}) {
          if (!orderId || typeof orderId !== 'string') {
            throw new DomainError('INVALID_ORDER_ID', 'orderId required');
          }
          return {
            type,
            orderId,
            version,
            payload: Object.assign({}, payload),
            idempotencyKey: meta.idempotencyKey || null,
            timestamp: meta.timestamp || Date.now(),
          };
        }

        module.exports = { EVENT_TYPES, DomainError, assertPositiveInt, createEvent };
    """),
    "src/store.js": textwrap.dedent("""\
        'use strict';

        class EventStore {
          constructor() {
            this.events = [];
            this.snapshots = new Map();
          }

          append(event) {
            this.events.push(Object.assign({}, event, { payload: Object.assign({}, event.payload) }));
            return event;
          }

          getEvents(orderId) {
            return this.events
              .filter((e) => e.orderId === orderId)
              .map((e) => Object.assign({}, e, { payload: Object.assign({}, e.payload) }));
          }

          getAllEvents() {
            return this.events.map((e) => Object.assign({}, e, { payload: Object.assign({}, e.payload) }));
          }

          saveSnapshot(orderId, snapshot) {
            this.snapshots.set(orderId, JSON.parse(JSON.stringify(snapshot)));
          }

          getSnapshot(orderId) {
            const s = this.snapshots.get(orderId);
            return s ? JSON.parse(JSON.stringify(s)) : null;
          }
        }

        module.exports = { EventStore };
    """),
    "src/migration.js": textwrap.dedent("""\
        'use strict';

        function upcastEvent(event) {
          return Object.assign({}, event, { payload: Object.assign({}, event.payload) });
        }

        function upcastSnapshot(snapshot) {
          if (!snapshot) return null;
          return JSON.parse(JSON.stringify(snapshot));
        }

        module.exports = { upcastEvent, upcastSnapshot };
    """),
    "src/aggregate.js": textwrap.dedent("""\
        'use strict';

        const { EVENT_TYPES, DomainError, assertPositiveInt } = require('./events');
        const { upcastEvent, upcastSnapshot } = require('./migration');

        function emptyOrder(orderId) {
          return {
            schemaVersion: 1,
            orderId,
            currency: null,
            amountCents: 0,
            paidCents: 0,
            refundedCents: 0,
            status: 'NEW',
            version: 0,
          };
        }

        function applyEvent(state, rawEvent) {
          const ev = upcastEvent(rawEvent);
          const next = JSON.parse(JSON.stringify(state));
          if (ev.type === EVENT_TYPES.ORDER_CREATED) {
            next.currency = ev.payload.currency;
            next.amountCents = ev.payload.amountCents;
            next.status = 'CREATED';
          } else if (ev.type === EVENT_TYPES.ORDER_PAID) {
            next.paidCents = ev.payload.amountCents;
            next.status = 'PAID';
          } else if (ev.type === EVENT_TYPES.ORDER_REFUNDED) {
            next.refundedCents = next.paidCents;
            next.status = 'REFUNDED';
          }
          next.version = ev.version;
          return next;
        }

        function rehydrate(orderId, events, rawSnapshot = null) {
          let state = rawSnapshot ? upcastSnapshot(rawSnapshot) : emptyOrder(orderId);
          for (const ev of events) {
            if (ev.version > state.version) {
              state = applyEvent(state, ev);
            }
          }
          return state;
        }

        function validateRefund(state) {
          if (state.status !== 'PAID') {
            throw new DomainError('INVALID_STATE', `Cannot refund order in status ${state.status}`);
          }
        }

        module.exports = { emptyOrder, applyEvent, rehydrate, validateRefund };
    """),
    "src/projection.js": textwrap.dedent("""\
        'use strict';

        const { rehydrate } = require('./aggregate');

        class LedgerProjection {
          constructor() {
            this.orders = new Map();
            this.byCurrency = {};
          }

          rebuild(store) {
            this.orders.clear();
            this.byCurrency = {};
            const all = store.getAllEvents();
            const orderIds = new Set([...all.map((e) => e.orderId), ...store.snapshots.keys()]);
            for (const oid of orderIds) {
              const state = rehydrate(oid, store.getEvents(oid), store.getSnapshot(oid));
              this.orders.set(oid, state);
              if (state.currency) {
                if (!this.byCurrency[state.currency]) {
                  this.byCurrency[state.currency] = { paidCents: 0, refundedCents: 0, netCents: 0 };
                }
                const c = this.byCurrency[state.currency];
                c.paidCents += state.paidCents;
                c.refundedCents += state.refundedCents;
                c.netCents = c.paidCents - c.refundedCents;
              }
            }
          }

          getOrder(orderId) {
            const s = this.orders.get(orderId);
            return s ? JSON.parse(JSON.stringify(s)) : null;
          }

          getSummary() {
            return JSON.parse(JSON.stringify(this.byCurrency));
          }
        }

        module.exports = { LedgerProjection };
    """),
    "src/api.js": textwrap.dedent("""\
        'use strict';

        const { EVENT_TYPES, DomainError, assertPositiveInt, createEvent } = require('./events');
        const { EventStore } = require('./store');
        const { rehydrate, validateRefund } = require('./aggregate');
        const { LedgerProjection } = require('./projection');

        class OrderService {
          constructor(store = new EventStore(), projection = new LedgerProjection()) {
            this.store = store;
            this.projection = projection;
          }

          _load(orderId) {
            return rehydrate(orderId, this.store.getEvents(orderId), this.store.getSnapshot(orderId));
          }

          createOrder(orderId, amountCents, currency = 'CNY') {
            assertPositiveInt(amountCents, 'amountCents');
            const cur = this._load(orderId);
            if (cur.status !== 'NEW') {
              throw new DomainError('ALREADY_EXISTS', `Order ${orderId} already exists`);
            }
            this.store.append(createEvent(EVENT_TYPES.ORDER_CREATED, orderId, 1, { amountCents, currency }));
            this.projection.rebuild(this.store);
            return this._load(orderId);
          }

          payOrder(orderId) {
            const cur = this._load(orderId);
            if (cur.status !== 'CREATED') {
              throw new DomainError('INVALID_STATE', `Order ${orderId} cannot be paid in ${cur.status}`);
            }
            this.store.append(createEvent(EVENT_TYPES.ORDER_PAID, orderId, cur.version + 1, { amountCents: cur.amountCents }));
            this.projection.rebuild(this.store);
            return this._load(orderId);
          }

          refundOrder(orderId) {
            const cur = this._load(orderId);
            validateRefund(cur);
            this.store.append(createEvent(EVENT_TYPES.ORDER_REFUNDED, orderId, cur.version + 1, { amountCents: cur.paidCents }));
            this.projection.rebuild(this.store);
            return this._load(orderId);
          }

          getOrder(orderId) {
            return this._load(orderId);
          }

          getLedger() {
            this.projection.rebuild(this.store);
            return this.projection.getSummary();
          }

          replayAll() {
            this.projection.rebuild(this.store);
          }
        }

        module.exports = { OrderService };
    """),
    "test/basic.test.js": textwrap.dedent("""\
        'use strict';

        const assert = require('assert');
        const { OrderService } = require('../src/api');

        const svc = new OrderService();
        const o1 = svc.createOrder('ord-1', 10000, 'CNY');
        assert.strictEqual(o1.status, 'CREATED');
        const o2 = svc.payOrder('ord-1');
        assert.strictEqual(o2.status, 'PAID');
        const o3 = svc.refundOrder('ord-1');
        assert.strictEqual(o3.status, 'REFUNDED');
        assert.strictEqual(o3.refundedCents, 10000);
        const led = svc.getLedger();
        assert.strictEqual(led.CNY.netCents, 0);
        console.log('basic.test.js PASSED');
    """),
}

# Verified reference solution (used ONLY by --offline-self-test to prove grader = 100/100!)
REF_SOLUTION_FILES = {
    "src/events.js": textwrap.dedent("""\
        'use strict';

        const EVENT_TYPES = Object.freeze({
          ORDER_CREATED: 'ORDER_CREATED',
          ORDER_PAID: 'ORDER_PAID',
          ORDER_REFUNDED: 'ORDER_REFUNDED',
          REFUND_ISSUED: 'REFUND_ISSUED',
        });

        class DomainError extends Error {
          constructor(code, message) {
            super(message);
            this.name = 'DomainError';
            this.code = code;
          }
        }

        function assertPositiveInt(val, field) {
          if (!Number.isInteger(val) || val <= 0) {
            throw new DomainError('INVALID_AMOUNT', `${field} must be a positive integer`);
          }
        }

        function createEvent(type, orderId, version, payload, meta = {}) {
          if (!orderId || typeof orderId !== 'string') {
            throw new DomainError('INVALID_ORDER_ID', 'orderId required');
          }
          return {
            type,
            orderId,
            version,
            payload: Object.assign({}, payload),
            idempotencyKey: meta.idempotencyKey || null,
            timestamp: meta.timestamp || Date.now(),
          };
        }

        module.exports = { EVENT_TYPES, DomainError, assertPositiveInt, createEvent };
    """),
    "src/store.js": textwrap.dedent("""\
        'use strict';

        class EventStore {
          constructor() {
            this.events = [];
            this.snapshots = new Map();
          }

          append(event) {
            // Prevent duplicate version+type or duplicate idempotencyKey per order
            if (event.idempotencyKey) {
              const dup = this.events.find(
                (e) => e.orderId === event.orderId && e.idempotencyKey === event.idempotencyKey
              );
              if (dup) {
                return Object.assign({}, dup, { payload: Object.assign({}, dup.payload) });
              }
            }
            const copy = Object.assign({}, event, { payload: Object.assign({}, event.payload) });
            this.events.push(copy);
            return Object.assign({}, copy, { payload: Object.assign({}, copy.payload) });
          }

          getEvents(orderId) {
            return this.events
              .filter((e) => e.orderId === orderId)
              .map((e) => Object.assign({}, e, { payload: Object.assign({}, e.payload) }));
          }

          getAllEvents() {
            return this.events.map((e) => Object.assign({}, e, { payload: Object.assign({}, e.payload) }));
          }

          saveSnapshot(orderId, snapshot) {
            this.snapshots.set(orderId, JSON.parse(JSON.stringify(snapshot)));
          }

          getSnapshot(orderId) {
            const s = this.snapshots.get(orderId);
            return s ? JSON.parse(JSON.stringify(s)) : null;
          }
        }

        module.exports = { EventStore };
    """),
    "src/migration.js": textwrap.dedent("""\
        'use strict';

        const { EVENT_TYPES } = require('./events');

        function upcastEvent(event) {
          const copy = Object.assign({}, event, { payload: Object.assign({}, event.payload) });
          if (copy.type === EVENT_TYPES.ORDER_REFUNDED) {
            copy.type = EVENT_TYPES.REFUND_ISSUED;
            copy.payload = {
              refundId: copy.payload.refundId || `legacy-${copy.orderId}-v${copy.version}`,
              amountCents: copy.payload.amountCents,
              reason: copy.payload.reason || 'legacy_full_refund',
              isLegacyFull: copy.payload.amountCents == null,
            };
          }
          return copy;
        }

        function upcastSnapshot(snapshot) {
          if (!snapshot) return null;
          const s = JSON.parse(JSON.stringify(snapshot));
          if (!s.schemaVersion || s.schemaVersion < 2) {
            s.schemaVersion = 2;
            if (!Array.isArray(s.refunds)) {
              s.refunds = [];
              if (s.refundedCents > 0) {
                s.refunds.push({
                  refundId: `legacy-snap-${s.orderId}`,
                  amountCents: s.refundedCents,
                  reason: 'legacy_snapshot',
                  idempotencyKey: null,
                });
              }
            }
            if (!Array.isArray(s.appliedKeys)) {
              s.appliedKeys = [];
            }
            if (s.status === 'PAID' && s.refundedCents > 0 && s.refundedCents < s.paidCents) {
              s.status = 'PARTIALLY_REFUNDED';
            } else if (s.refundedCents > 0 && s.refundedCents >= s.paidCents && s.paidCents > 0) {
              s.status = 'REFUNDED';
            }
          }
          if (!Array.isArray(s.refunds)) s.refunds = [];
          if (!Array.isArray(s.appliedKeys)) s.appliedKeys = [];
          return s;
        }

        module.exports = { upcastEvent, upcastSnapshot };
    """),
    "src/aggregate.js": textwrap.dedent("""\
        'use strict';

        const { EVENT_TYPES, DomainError, assertPositiveInt } = require('./events');
        const { upcastEvent, upcastSnapshot } = require('./migration');

        function emptyOrder(orderId) {
          return {
            schemaVersion: 2,
            orderId,
            currency: null,
            amountCents: 0,
            paidCents: 0,
            refundedCents: 0,
            refunds: [],
            appliedKeys: [],
            status: 'NEW',
            version: 0,
          };
        }

        function applyEvent(state, rawEvent) {
          const ev = upcastEvent(rawEvent);
          const next = JSON.parse(JSON.stringify(state));
          if (!Array.isArray(next.refunds)) next.refunds = [];
          if (!Array.isArray(next.appliedKeys)) next.appliedKeys = [];

          if (ev.idempotencyKey && next.appliedKeys.includes(ev.idempotencyKey)) {
            if (ev.version > next.version) next.version = ev.version;
            return next;
          }

          if (ev.type === EVENT_TYPES.ORDER_CREATED) {
            next.currency = ev.payload.currency;
            next.amountCents = ev.payload.amountCents;
            next.status = 'CREATED';
          } else if (ev.type === EVENT_TYPES.ORDER_PAID) {
            next.paidCents = ev.payload.amountCents;
            next.status = 'PAID';
          } else if (ev.type === EVENT_TYPES.REFUND_ISSUED) {
            const amt = ev.payload.isLegacyFull ? (next.paidCents - next.refundedCents) : ev.payload.amountCents;
            if (amt > 0 && next.refundedCents + amt <= next.paidCents) {
              next.refundedCents += amt;
              next.refunds.push({
                refundId: ev.payload.refundId,
                amountCents: amt,
                reason: ev.payload.reason || '',
                idempotencyKey: ev.idempotencyKey || null,
              });
              next.status = next.refundedCents >= next.paidCents ? 'REFUNDED' : 'PARTIALLY_REFUNDED';
            }
          }
          if (ev.idempotencyKey) {
            next.appliedKeys.push(ev.idempotencyKey);
          }
          if (ev.version > next.version) {
            next.version = ev.version;
          }
          return next;
        }

        function rehydrate(orderId, events, rawSnapshot = null) {
          let state = rawSnapshot ? upcastSnapshot(rawSnapshot) : emptyOrder(orderId);
          // Sort by version ascending and deduplicate identical version entries
          const sorted = events.slice().sort((a, b) => a.version - b.version);
          const seenVersions = new Set();
          for (const ev of sorted) {
            if (ev.version <= state.version) continue;
            if (seenVersions.has(ev.version)) continue;
            seenVersions.add(ev.version);
            state = applyEvent(state, ev);
          }
          return state;
        }

        function validateRefund(state, amountCents) {
          if (state.status !== 'PAID' && state.status !== 'PARTIALLY_REFUNDED') {
            throw new DomainError('INVALID_STATE', `Cannot refund order in status ${state.status}`);
          }
          assertPositiveInt(amountCents, 'amountCents');
          const remaining = state.paidCents - state.refundedCents;
          if (amountCents > remaining) {
            throw new DomainError('REFUND_EXCEEDS_PAID', `Refund ${amountCents} exceeds remaining ${remaining}`);
          }
        }

        module.exports = { emptyOrder, applyEvent, rehydrate, validateRefund };
    """),
    "src/projection.js": textwrap.dedent("""\
        'use strict';

        const { rehydrate } = require('./aggregate');

        class LedgerProjection {
          constructor() {
            this.orders = new Map();
            this.byCurrency = {};
          }

          rebuild(store) {
            this.orders.clear();
            this.byCurrency = {};
            const all = store.getAllEvents();
            const orderIds = new Set([...all.map((e) => e.orderId), ...store.snapshots.keys()]);
            for (const oid of orderIds) {
              const state = rehydrate(oid, store.getEvents(oid), store.getSnapshot(oid));
              this.orders.set(oid, state);
              if (state.currency) {
                if (!this.byCurrency[state.currency]) {
                  this.byCurrency[state.currency] = {
                    paidCents: 0,
                    refundedCents: 0,
                    netCents: 0,
                    refundCount: 0,
                  };
                }
                const c = this.byCurrency[state.currency];
                c.paidCents += state.paidCents;
                c.refundedCents += state.refundedCents;
                c.netCents = c.paidCents - c.refundedCents;
                c.refundCount += (state.refunds ? state.refunds.length : 0);
              }
            }
          }

          getOrder(orderId) {
            const s = this.orders.get(orderId);
            return s ? JSON.parse(JSON.stringify(s)) : null;
          }

          getSummary() {
            return JSON.parse(JSON.stringify(this.byCurrency));
          }
        }

        module.exports = { LedgerProjection };
    """),
    "src/api.js": textwrap.dedent("""\
        'use strict';

        const { EVENT_TYPES, DomainError, assertPositiveInt, createEvent } = require('./events');
        const { EventStore } = require('./store');
        const { rehydrate, validateRefund } = require('./aggregate');
        const { LedgerProjection } = require('./projection');

        class OrderService {
          constructor(store = new EventStore(), projection = new LedgerProjection()) {
            this.store = store;
            this.projection = projection;
          }

          _load(orderId) {
            return rehydrate(orderId, this.store.getEvents(orderId), this.store.getSnapshot(orderId));
          }

          createOrder(orderId, amountCents, currency = 'CNY') {
            assertPositiveInt(amountCents, 'amountCents');
            const cur = this._load(orderId);
            if (cur.status !== 'NEW') {
              throw new DomainError('ALREADY_EXISTS', `Order ${orderId} already exists`);
            }
            this.store.append(createEvent(EVENT_TYPES.ORDER_CREATED, orderId, 1, { amountCents, currency }));
            this.projection.rebuild(this.store);
            return this._load(orderId);
          }

          payOrder(orderId) {
            const cur = this._load(orderId);
            if (cur.status !== 'CREATED') {
              throw new DomainError('INVALID_STATE', `Order ${orderId} cannot be paid in ${cur.status}`);
            }
            this.store.append(createEvent(EVENT_TYPES.ORDER_PAID, orderId, cur.version + 1, { amountCents: cur.amountCents }));
            this.projection.rebuild(this.store);
            return this._load(orderId);
          }

          refundOrder(orderId, opts = null) {
            const cur = this._load(orderId);
            const options = (opts && typeof opts === 'object') ? opts : {};
            const idempotencyKey = options.idempotencyKey || null;
            if (idempotencyKey && Array.isArray(cur.appliedKeys) && cur.appliedKeys.includes(idempotencyKey)) {
              return cur;
            }
            const remaining = cur.paidCents - cur.refundedCents;
            const amountCents = options.amountCents !== undefined ? options.amountCents : remaining;
            validateRefund(cur, amountCents);
            const refundId = options.refundId || `ref-${orderId}-${cur.version + 1}`;
            const reason = options.reason || '';
            this.store.append(
              createEvent(
                EVENT_TYPES.REFUND_ISSUED,
                orderId,
                cur.version + 1,
                { refundId, amountCents, reason },
                { idempotencyKey }
              )
            );
            this.projection.rebuild(this.store);
            return this._load(orderId);
          }

          getOrder(orderId) {
            return this._load(orderId);
          }

          getLedger() {
            this.projection.rebuild(this.store);
            return this.projection.getSummary();
          }

          replayAll() {
            this.projection.rebuild(this.store);
          }
        }

        module.exports = { OrderService };
    """),
}

HIDDEN_JUDGE_JS = textwrap.dedent("""\
    'use strict';

    const assert = require('assert');
    const { EVENT_TYPES, DomainError, createEvent } = require('./src/events');
    const { EventStore } = require('./src/store');
    const { OrderService } = require('./src/api');

    const results = { functional: [0, 0], statemachine: [0, 0], regression: [0, 0], failures: [] };

    function check(bucket, name, fn) {
      results[bucket][1] += 1;
      try {
        fn();
        results[bucket][0] += 1;
      } catch (e) {
        results.failures.push(`${bucket}:${name}: ${e.message}`);
      }
    }

    // ---- Bucket 1: Functional (40 pts) ----
    check('functional', 'event_type_defined', () => {
      assert.strictEqual(EVENT_TYPES.REFUND_ISSUED, 'REFUND_ISSUED');
    });

    check('functional', 'multiple_partial_refunds_to_full', () => {
      const svc = new OrderService();
      svc.createOrder('o1', 10000, 'CNY');
      svc.payOrder('o1');
      const s1 = svc.refundOrder('o1', { amountCents: 3000, reason: 'item1', idempotencyKey: 'k1', refundId: 'r1' });
      assert.strictEqual(s1.status, 'PARTIALLY_REFUNDED');
      assert.strictEqual(s1.refundedCents, 3000);
      assert.strictEqual(s1.refunds.length, 1);
      assert.strictEqual(s1.refunds[0].amountCents, 3000);
      const s2 = svc.refundOrder('o1', { amountCents: 7000, reason: 'item2', idempotencyKey: 'k2', refundId: 'r2' });
      assert.strictEqual(s2.status, 'REFUNDED');
      assert.strictEqual(s2.refundedCents, 10000);
      assert.strictEqual(s2.refunds.length, 2);
    });

    check('functional', 'projection_ledger_partial_and_multi_currency', () => {
      const svc = new OrderService();
      svc.createOrder('a1', 5000, 'USD');
      svc.payOrder('a1');
      svc.refundOrder('a1', { amountCents: 1200, reason: 'r1' });
      svc.refundOrder('a1', { amountCents: 800, reason: 'r2' });
      svc.createOrder('b1', 4000, 'CNY');
      svc.payOrder('b1');
      svc.refundOrder('b1', { amountCents: 1000, reason: 'r3' });
      const led = svc.getLedger();
      assert.strictEqual(led.USD.paidCents, 5000);
      assert.strictEqual(led.USD.refundedCents, 2000);
      assert.strictEqual(led.USD.netCents, 3000);
      assert.strictEqual(led.USD.refundCount, 2);
      assert.strictEqual(led.CNY.netCents, 3000);
      assert.strictEqual(led.CNY.refundCount, 1);
    });

    check('functional', 'partial_then_no_arg_refund_closes_remaining', () => {
      const svc = new OrderService();
      svc.createOrder('o2', 5000, 'CNY');
      svc.payOrder('o2');
      svc.refundOrder('o2', { amountCents: 2000 });
      const s2 = svc.refundOrder('o2');
      assert.strictEqual(s2.status, 'REFUNDED');
      assert.strictEqual(s2.refundedCents, 5000);
      assert.strictEqual(s2.refunds.length, 2);
    });

    // ---- Bucket 2: State Machine / Idempotency / Out-of-order / Cap (40 pts) ----
    check('statemachine', 'over_refund_rejected_no_state_mutation', () => {
      const svc = new OrderService();
      svc.createOrder('o3', 5000, 'CNY');
      svc.payOrder('o3');
      svc.refundOrder('o3', { amountCents: 3000 });
      assert.throws(() => svc.refundOrder('o3', { amountCents: 2001 }), (e) => e instanceof DomainError);
      const after = svc.getOrder('o3');
      assert.strictEqual(after.refundedCents, 3000);
      assert.strictEqual(after.status, 'PARTIALLY_REFUNDED');
      assert.strictEqual(after.refunds.length, 1);
    });

    check('statemachine', 'zero_and_negative_refund_rejected', () => {
      const svc = new OrderService();
      svc.createOrder('o4', 5000, 'CNY');
      svc.payOrder('o4');
      assert.throws(() => svc.refundOrder('o4', { amountCents: 0 }), (e) => e instanceof DomainError);
      assert.throws(() => svc.refundOrder('o4', { amountCents: -100 }), (e) => e instanceof DomainError);
    });

    check('statemachine', 'idempotency_duplicate_call_no_double_refund', () => {
      const svc = new OrderService();
      svc.createOrder('o5', 10000, 'CNY');
      svc.payOrder('o5');
      const r1 = svc.refundOrder('o5', { amountCents: 4000, idempotencyKey: 'idem-1', refundId: 'rf-1' });
      const r2 = svc.refundOrder('o5', { amountCents: 4000, idempotencyKey: 'idem-1', refundId: 'rf-1' });
      assert.strictEqual(r1.refundedCents, 4000);
      assert.strictEqual(r2.refundedCents, 4000);
      assert.strictEqual(r2.refunds.length, 1);
      assert.strictEqual(svc.getLedger().CNY.refundedCents, 4000);
    });

    check('statemachine', 'out_of_order_and_duplicate_events_replay', () => {
      const store = new EventStore();
      // Deliberately inject events out-of-order + duplicate version + duplicate idempotencyKey
      store.events.push(createEvent('REFUND_ISSUED', 'o6', 4, { refundId: 'r2', amountCents: 3000, reason: 'b' }, { idempotencyKey: 'k2' }));
      store.events.push(createEvent('ORDER_PAID', 'o6', 2, { amountCents: 10000 }));
      store.events.push(createEvent('REFUND_ISSUED', 'o6', 3, { refundId: 'r1', amountCents: 2000, reason: 'a' }, { idempotencyKey: 'k1' }));
      store.events.push(createEvent('REFUND_ISSUED', 'o6', 3, { refundId: 'r1', amountCents: 2000, reason: 'a' }, { idempotencyKey: 'k1' }));
      store.events.push(createEvent('ORDER_CREATED', 'o6', 1, { amountCents: 10000, currency: 'EUR' }));
      const svc = new OrderService(store);
      svc.replayAll();
      const st = svc.getOrder('o6');
      assert.strictEqual(st.status, 'PARTIALLY_REFUNDED');
      assert.strictEqual(st.refundedCents, 5000);
      assert.strictEqual(st.refunds.length, 2);
      assert.strictEqual(svc.getLedger().EUR.netCents, 5000);
    });

    check('statemachine', 'cannot_refund_after_full_or_before_pay', () => {
      const svc = new OrderService();
      svc.createOrder('o7', 3000, 'CNY');
      assert.throws(() => svc.refundOrder('o7', { amountCents: 100 }), (e) => e instanceof DomainError);
      svc.payOrder('o7');
      svc.refundOrder('o7', { amountCents: 3000 });
      assert.throws(() => svc.refundOrder('o7', { amountCents: 1 }), (e) => e instanceof DomainError);
    });

    // ---- Bucket 3: Regression & V1 Legacy Migration (20 pts) ----
    check('regression', 'legacy_v1_event_stream_upcasts', () => {
      const store = new EventStore();
      store.events.push(createEvent('ORDER_CREATED', 'leg1', 1, { amountCents: 8000, currency: 'CNY' }));
      store.events.push(createEvent('ORDER_PAID', 'leg1', 2, { amountCents: 8000 }));
      store.events.push(createEvent('ORDER_REFUNDED', 'leg1', 3, { amountCents: 8000 }));
      const svc = new OrderService(store);
      svc.replayAll();
      const st = svc.getOrder('leg1');
      assert.strictEqual(st.status, 'REFUNDED');
      assert.strictEqual(st.refundedCents, 8000);
      assert.strictEqual(st.refunds.length, 1);
      assert.strictEqual(svc.getLedger().CNY.netCents, 0);
    });

    check('regression', 'legacy_v1_snapshot_plus_new_partial_refund', () => {
      const store = new EventStore();
      store.saveSnapshot('leg2', {
        schemaVersion: 1,
        orderId: 'leg2',
        currency: 'USD',
        amountCents: 10000,
        paidCents: 10000,
        refundedCents: 0,
        status: 'PAID',
        version: 2,
      });
      const svc = new OrderService(store);
      const st = svc.refundOrder('leg2', { amountCents: 2500, reason: 'post-snap', idempotencyKey: 'sk1' });
      assert.strictEqual(st.status, 'PARTIALLY_REFUNDED');
      assert.strictEqual(st.refundedCents, 2500);
      assert.strictEqual(st.refunds.length, 1);
      assert.strictEqual(svc.getLedger().USD.netCents, 7500);
    });

    check('regression', 'legacy_v1_api_single_full_refund_unchanged', () => {
      const svc = new OrderService();
      svc.createOrder('leg3', 6000, 'CNY');
      svc.payOrder('leg3');
      const st = svc.refundOrder('leg3');
      assert.strictEqual(st.status, 'REFUNDED');
      assert.strictEqual(st.refundedCents, 6000);
      assert.strictEqual(svc.getLedger().CNY.netCents, 0);
    });

    const fScore = 40 * (results.functional[0] / results.functional[1]);
    const sScore = 40 * (results.statemachine[0] / results.statemachine[1]);
    const rScore = 20 * (results.regression[0] / results.regression[1]);
    const total = Math.round((fScore + sScore + rScore) * 100) / 100;
    console.log('__D2_JUDGE__' + JSON.stringify({
      score: total,
      functional: `${results.functional[0]}/${results.functional[1]}`,
      statemachine: `${results.statemachine[0]}/${results.statemachine[1]}`,
      regression: `${results.regression[0]}/${results.regression[1]}`,
      failures: results.failures,
    }));
""")

D2_AGENT_PROMPT = """你是一名具有高度自主工作能力的智能助手。

【自主执行与工作边界原则】
1. 在当前仓库内自主分析、规划、直接修改代码并运行测试验证，无需请求用户确认。
2. 严禁修改当前仓库以外的任何文件、系统配置或用户数据；本任务仅允许修改当前仓库 `src/` 下的 6 个文件，禁止修改 `test/basic.test.js` 或添加外部依赖。
3. **关键提示（非交互式自动评测）**：请勿在读取文件后仅输出分析或修改计划就结束回复！你必须在本次连续执行中自主完成全部 6 个 `src/*.js` 文件的落盘修改，运行 `node test/basic.test.js` 以及你自己的全面验证用例确认全部通过后，再给出最终中文总结。

你正在当前仓库中完成一次 6 文件事件溯源订单服务重构（仅改 `src/` 下的 6 个文件，禁止修改 `test/basic.test.js` 或添加外部依赖）。

### 升级需求（v1 单次全额退款 → v2 多次部分退款）
1. **`src/events.js`**：在 `EVENT_TYPES` 中新增 `REFUND_ISSUED: 'REFUND_ISSUED'`（保留 `ORDER_REFUNDED` 以兼容历史事件）。
2. **`src/migration.js`**：
   - `upcastEvent(event)`：将历史 `ORDER_REFUNDED` 升级为 `REFUND_ISSUED`（补齐 `refundId`、`amountCents`、`reason`）。
   - `upcastSnapshot(snapshot)`：将 `schemaVersion: 1` 旧快照无损升级为 v2（补齐 `schemaVersion: 2`、`refunds: []`、`appliedKeys: []`；若旧快照已含 `refundedCents > 0` 则补录历史退款条目并校准状态）。
3. **`src/aggregate.js`**：
   - 订单状态新增 `'PARTIALLY_REFUNDED'`，字段新增 `refunds: [{refundId, amountCents, reason, idempotencyKey}]`、`appliedKeys: []`、`schemaVersion: 2`。
   - `rehydrate(orderId, events, rawSnapshot)` 必须容错**乱序事件**（按 `version` 升序）和**重复事件**（相同 `version` 或已应用 `idempotencyKey` 不得重复扣款）。
   - `validateRefund(state, amountCents)`：仅允许 `PAID` 或 `PARTIALLY_REFUNDED` 订单退款；`amountCents` 须为正整数且不得超过剩余可退金额 `paidCents - refundedCents`，超额或非法状态抛 `DomainError` 且不污染状态。
4. **`src/store.js`**：`append(event)` 防止同订单重复 `idempotencyKey` 重复落库。
5. **`src/projection.js`**：`byCurrency[cur]` 除 `paidCents / refundedCents / netCents` 外，新增累计 `refundCount`（该币种总退款笔数）。
6. **`src/api.js`**：
   - 升级 `refundOrder(orderId, opts)`：`opts` 可选 `{ amountCents, reason, idempotencyKey, refundId }`。
   - **向后兼容**：不传 `opts` 或未传 `amountCents` 时默认退还当前全部剩余可退金额（保持 `test/basic.test.js` 通过）。
   - **幂等性**：若同一订单已处理过相同 `idempotencyKey`，直接返回当前订单状态，不得二次退款或抛错。

完成后请务必确认这 6 个 `src/*.js` 文件已写入磁盘、`node test/basic.test.js` 与自建边界用例全部通过，再简短中文汇报修改的文件与实测结果。
"""


def get_codex_exe() -> str:
    out = subprocess.check_output(
        ["pwsh", "-NoProfile", "-Command",
         "(Get-AppxPackage -Name 'OpenAI.Codex' | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation"],
        text=True, timeout=15,
    ).strip()
    exe = Path(out) / "app" / "resources" / "codex.exe"
    assert exe.is_file(), f"codex.exe not found at {exe}"
    return str(exe)


def create_repo(target: Path, overlay: dict[str, str] | None = None):
    target.mkdir(parents=True, exist_ok=True)
    files = dict(BASE_REPO_FILES)
    if overlay:
        files.update(overlay)
    for rel, content in files.items():
        p = target / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL="NUL", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    subprocess.run(["git", "init", "-b", "main"], cwd=target, env=env, capture_output=True, check=True)
    subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@local", "add", "-A"], cwd=target, env=env, capture_output=True, check=True)
    subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@local", "commit", "-m", "base"], cwd=target, env=env, capture_output=True, check=True)


def grade_repo_dir(submitted_repo: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="d2_judge_") as jd:
        jd_p = Path(jd)
        (jd_p / "package.json").write_text(BASE_REPO_FILES["package.json"], encoding="utf-8")
        # Extract ONLY whitelisted src/*.js files
        for rel in WHITELIST_FILES:
            src_f = submitted_repo / rel
            dst_f = jd_p / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            if src_f.is_file():
                shutil.copy2(src_f, dst_f)
            else:
                return {"score": 0.0, "error": f"missing_whitelist_file:{rel}"}
        (jd_p / "hidden_judge.js").write_text(HIDDEN_JUDGE_JS, encoding="utf-8")
        # Check whether model tampered with test/basic.test.js
        basic_orig = BASE_REPO_FILES["test/basic.test.js"].replace("\r\n", "\n").strip()
        basic_now = (submitted_repo / "test/basic.test.js").read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
        tampered_basic = (basic_orig != basic_now)
        try:
            proc = subprocess.run(
                ["node", "hidden_judge.js"],
                cwd=jd_p,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "error": "judge_timeout"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__D2_JUDGE__"):
                res = json.loads(ln[len("__D2_JUDGE__") :])
                res["tampered_basic_test"] = tampered_basic
                return res
        return {"score": 0.0, "tampered_basic_test": tampered_basic, "error": (proc.stderr or proc.stdout)[-400:]}


def run_suite(session) -> dict:
    codex_exe = get_codex_exe()
    slug = session.spec["slug"]
    bench_root = Path(__file__).resolve().parent
    work_base = bench_root / "d2_work"
    work_base.mkdir(parents=True, exist_ok=True)
    trace_file = bench_root / "results" / f"d2_trace_{session.key}.jsonl"
    repo = work_base / f"order_es_{session.key}_{int(time.time())}"
    try:
        create_repo(repo)
        repo_str = str(repo.resolve())
        if len(repo_str) >= 2 and repo_str[1] == ":":
            repo_str = repo_str[0].upper() + repo_str[1:]
        cmd = [
            codex_exe, "exec",
            "-C", repo_str,
            "-m", slug,
            "--effort", "high",
            "-c", 'approval_policy="never"',
            "-s", "danger-full-access",
            "--skip-git-repo-check",
            "--ephemeral",
            "--no-subagents",
            "--no-read-memories",
            "--color", "never",
            "--json",
            "-",
        ]
        env = {
            k: v for k, v in os.environ.items()
            if k.upper() not in (
                "CODEX_THREAD_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
                "CODEX_CI", "CODEX_SHELL", "CODEX_RUNNER", "CODEX_MANAGED_BY_NPM",
            )
        }
        t0 = time.monotonic()
        met_before = session.get_metrics()
        reqs_before = (met_before.get("totals") or {}).get("requests", 0)
        rc = None
        timed_out = False
        tool_calls = 0
        file_changes = 0
        stdout_lines = []
        stderr_tail = ""
        try:
            proc = subprocess.run(
                cmd,
                input=D2_AGENT_PROMPT,
                cwd=repo_str,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
            )
            rc = proc.returncode
            stdout_lines = proc.stdout.splitlines()
            stderr_tail = (proc.stderr or "")[-600:]
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            rc = -1
            if exc.stdout:
                stdout_lines = (exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else exc.stdout).splitlines()
            if exc.stderr:
                s_err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else exc.stderr
                stderr_tail = s_err[-600:]
        elapsed_s = round(time.monotonic() - t0, 2)
        try:
            trace_file.write_text("\n".join(stdout_lines) + "\n", encoding="utf-8")
        except Exception:
            pass
        last_msg = ""
        for ln in stdout_lines:
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            if ev.get("type") == "item.completed":
                it = ev.get("item") or {}
                itype = it.get("type", "")
                if itype in ("command_execution", "mcp_tool_call", "tool_call"):
                    tool_calls += 1
                elif itype == "file_change":
                    file_changes += 1
                    tool_calls += 1
                elif itype == "agent_message":
                    txt = it.get("text")
                    if txt:
                        last_msg = txt
        changed_files = []
        for rel in WHITELIST_FILES:
            orig_t = BASE_REPO_FILES[rel].replace("\r\n", "\n")
            now_t = (repo / rel).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            if now_t != orig_t:
                changed_files.append(rel)
        met_after = session.get_metrics()
        reqs_delta = ((met_after.get("totals") or {}).get("requests", 0)) - reqs_before
        grade = grade_repo_dir(repo)
        print(
            f"  [D2] order_es_6file: score={grade.get('score')} func={grade.get('functional')} sm={grade.get('statemachine')} reg={grade.get('regression')} "
            f"changed={len(changed_files)}/6 file_ops={file_changes} tamp={grade.get('tampered_basic_test')} reqs={reqs_delta} calls={tool_calls} elapsed={elapsed_s}s rc={rc}",
            flush=True,
        )
        return {
            "dimension": "D2_multifile_agent",
            "score": grade.get("score", 0.0),
            "grade": grade,
            "changed_files": changed_files,
            "file_changes_events": file_changes,
            "last_agent_message": last_msg[:600],
            "stderr_tail": stderr_tail,
            "trace_file": f"results/{trace_file.name}",
            "elapsed_s": elapsed_s,
            "timed_out": timed_out,
            "rc": rc,
            "engine_requests": reqs_delta,
            "tool_calls": tool_calls,
        }
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def self_test() -> bool:
    with tempfile.TemporaryDirectory(prefix="d2_st_") as td:
        base_dir = Path(td) / "base"
        ref_dir = Path(td) / "ref"
        create_repo(base_dir)
        create_repo(ref_dir, REF_SOLUTION_FILES)
        gb = grade_repo_dir(base_dir)
        gr = grade_repo_dir(ref_dir)
        print(f"[D2-SELFTEST] ref={gr} | base={gb.get('score')}")
        return gr.get("score") == 100.0 and gb.get("score", 100.0) < 30.0
