import assert from "node:assert/strict";
import { test } from "node:test";

import { loadStandalone } from "./load.mjs";

const { deviceCount, pageAddress, screenState } = await loadStandalone("screen.js");

const paired = { server: { paired: true }, network: { kind: "wired", address: "192.0.2.10" } };

test("a box connected to its server tells it is connected", () => {
    assert.equal(screenState(paired), "connected");
});

test("a box with no server tells it is not paired", () => {
    assert.equal(screenState({ ...paired, server: { paired: false } }), "not_paired");
});

test("a box on its own access point tells so, paired or not", () => {
    for (const server of [{ paired: true }, { paired: false }]) {
        assert.equal(screenState({ server, network: { kind: "access_point", address: "10.11.12.1" } }), "access_point");
    }
});

test("the page of the box is opened by its address on the network, by the address of its access point on its own", () => {
    assert.equal(pageAddress(paired.network), "https://192.0.2.10");
    assert.equal(pageAddress({ kind: "access_point", address: "10.11.12.1" }), "http://10.11.12.1");
    assert.equal(pageAddress({ kind: "none", address: "" }), "");
});

test("the box counts the devices of its status", () => {
    assert.equal(deviceCount({ devices: [{ identifier: "a" }, { identifier: "b" }] }), 2);
    assert.equal(deviceCount({ devices: [] }), 0);
    assert.equal(deviceCount({}), 0);
});
