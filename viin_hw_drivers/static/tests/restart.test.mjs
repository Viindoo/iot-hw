import assert from "node:assert/strict";
import { test } from "node:test";

import { loadStandalone } from "./load.mjs";

const { restartSeen } = await loadStandalone("restart.js");

test("a box that was out of reach at one look restarted", () => {
    assert.equal(restartSeen(true, 100, 100), true);
});

test("a box that answers with another start than before restarted, though no look found it out of reach", () => {
    assert.equal(restartSeen(false, 100, 250), true);
});

test("a box that answers with the start it had before has not restarted", () => {
    assert.equal(restartSeen(false, 100, 100), false);
});

test("a page that never had an answer sees a restart only by the outage", () => {
    assert.equal(restartSeen(false, undefined, 250), false);
    assert.equal(restartSeen(true, undefined, 250), true);
});
