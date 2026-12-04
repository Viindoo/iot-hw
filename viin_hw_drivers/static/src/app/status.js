/* global owl */
/* The page the screen of the box shows when no till uses it: where the box is connected, and how to open its page. */

import { send } from "./api.js";
import { initialLanguage, loadTexts, setLanguage, t } from "./i18n.js";
import { deviceCount, pageAddress, screenState } from "./screen.js";

const { Component, mount, useState, xml, onMounted, onWillUnmount } = owl;

const PERIOD = 5000;

class StatusPage extends Component {
    static props = {};
    static template = xml`
        <header class="viin-header">
            <div class="viin-header-inner">
                <div class="viin-brand"><img class="viin-logo" src="/viin_hw_drivers/static/img/viindoo-logo.svg" alt="Viindoo" width="119" height="28"/> <span>IoT Box</span></div>
                <div class="viin-box-name" t-esc="boxName"/>
            </div>
        </header>
        <main class="viin-main viin-screen" t-att-data-state="state">
            <p t-if="!state" class="viin-muted" t-esc="t('screen.reading')"/>
            <div t-else="" class="viin-screen-grid">
                <section class="viin-card">
                    <div class="viin-card-head"><h2 t-esc="t('screen.group.' + state)"/></div>
                    <div class="viin-card-body">
                        <dl class="viin-rows">
                            <div class="viin-row">
                                <dt t-esc="t('screen.status')"/>
                                <dd><span t-attf-class="badge {{ badge }}" t-esc="t('screen.state.' + state)"/></dd>
                            </div>
                            <div class="viin-row" t-if="state === 'connected'">
                                <dt t-esc="t('screen.server')"/><dd class="viin-break" t-esc="data.server.address"/>
                            </div>
                            <div class="viin-row" t-if="state === 'connected'">
                                <dt t-esc="t('screen.devices')"/><dd t-esc="t('screen.device_count', {count: devices})"/>
                            </div>
                        </dl>
                        <p t-if="state !== 'connected'" t-esc="t('screen.how.' + state)"/>
                    </div>
                </section>
                <section class="viin-card">
                    <div class="viin-card-head"><h2 t-esc="t(state === 'access_point' ? 'screen.group.wifi' : 'screen.group.page')"/></div>
                    <div class="viin-card-body">
                        <dl class="viin-rows">
                            <div class="viin-row" t-if="state === 'access_point'">
                                <dt t-esc="t('screen.wifi_name')"/><dd class="viin-break" t-esc="data.screen.access_point_name"/>
                            </div>
                            <div class="viin-row" t-if="address">
                                <dt t-esc="t('screen.address')"/><dd class="viin-break" t-esc="address"/>
                            </div>
                            <div class="viin-row" t-if="state === 'connected'">
                                <dt t-esc="t('screen.network')"/><dd t-esc="t('network.kind_' + data.network.kind)"/>
                            </div>
                        </dl>
                        <img t-if="data.screen.qr_wifi" class="viin-qr" t-att-src="data.screen.qr_wifi" t-att-alt="t('screen.qr_wifi')"/>
                        <img t-if="data.screen.qr_url" class="viin-qr" t-att-src="data.screen.qr_url" t-att-alt="t('screen.qr_page')"/>
                    </div>
                </section>
            </div>
        </main>`;

    setup() {
        this.t = t;
        this.data = useState({
            network: { kind: "", address: "" },
            server: {},
            screen: {},
            advanced: { identity: {} },
        });
        this.shown = useState({ ready: false });
        onMounted(() => this.look());
        onWillUnmount(() => clearTimeout(this.timer));
    }

    async look() {
        const { body } = await send("/viin_hw/status?screen_page=1");
        if (body && body.network && body.server && body.screen) {
            Object.assign(this.data, body);
            this.shown.ready = true;
        }
        this.timer = setTimeout(() => this.look(), PERIOD);
    }

    get state() {
        return this.shown.ready ? screenState(this.data) : "";
    }

    get badge() {
        return {
            connected: "text-bg-success",
            not_paired: "text-bg-warning",
            access_point: "text-bg-danger",
        }[this.state];
    }

    get boxName() {
        return this.data.advanced.identity.hostname || "";
    }

    get devices() {
        return deviceCount(this.data);
    }

    /* The address a person types to open the page of the box. */
    get address() {
        return pageAddress(this.data.network);
    }
}

async function start() {
    await loadTexts();
    setLanguage(initialLanguage());
    await mount(StatusPage, document.body);
}

/* The start guard of the page (views/start_guard.js) tells the person and loads the page again. */
start().catch((error) => {
    console.error("The page of the screen could not start", error);
    window.viinBoxStartFailed();
});
