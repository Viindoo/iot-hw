import assert from "node:assert/strict";
import { test } from "node:test";

import { loadStandalone } from "./load.mjs";

const { clockGap } = await loadStandalone("clock.js");

test("a server ahead of the box is shown as the server being ahead, by the seconds it is", () => {
    assert.deepEqual(clockGap(40), { label: "clock.difference", seconds: 40 });
});

test("a box ahead of the server is shown as the box being ahead, by a number of seconds with no sign", () => {
    assert.deepEqual(clockGap(-40), { label: "clock.box_ahead", seconds: 40 });
});

test("clocks that agree are shown as the server being ahead by none", () => {
    assert.deepEqual(clockGap(0), { label: "clock.difference", seconds: 0 });
});
