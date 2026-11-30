/* What the page of the screen of the box says of the box. */

const ACCESS_POINT_ADDRESS = "http://10.11.12.1";

/* The state of the box the page tells: on its own access point, connected to its server, or not connected yet. */
export function screenState(status) {
    if (status.network.kind === "access_point") {
        return "access_point";
    }
    return status.server.paired ? "connected" : "not_paired";
}

/* The address a person types to open the page of the box; empty when the box has none. */
export function pageAddress(network) {
    if (network.kind === "access_point") {
        return ACCESS_POINT_ADDRESS;
    }
    return network.address ? `https://${network.address}` : "";
}

/* How many devices the box has: the devices of its status, as the box page lists them. */
export function deviceCount(status) {
    return Array.isArray(status.devices) ? status.devices.length : 0;
}
