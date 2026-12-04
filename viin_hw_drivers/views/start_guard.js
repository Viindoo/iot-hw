/* Keeps a page of the box from staying blank. The page puts this file in itself, ahead of its application, so that it
 * holds when a file of the application does not load: a module that fails to load stops the whole application, and
 * nothing of the application then runs to say so. A script that fails to load, or an application that reports it could
 * not start (viinBoxStartFailed), shows what happened and loads the page again after a pause, as many times as it
 * takes until the page opens. A page that is only slow to start is left alone. The text is in both languages: the
 * page has not chosen one yet, since the application that chooses it is what failed. */
(function () {
    "use strict";

    var RETRY_AFTER = 10000;
    var failed = false;

    function line(tag, text) {
        var node = document.createElement(tag);
        node.textContent = text;
        return node;
    }

    function fail() {
        if (failed) {
            return;
        }
        failed = true;
        var message = document.createElement("div");
        message.setAttribute("role", "alert");
        message.style.cssText =
            "position:fixed;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;" +
            "gap:.5rem;padding:1.5rem;text-align:center;background:#fff;color:#1F2328;" +
            "font-family:system-ui,sans-serif;font-size:1.1rem;border-top:4px solid #00BBCE";
        message.append(
            line("strong", "The page could not be loaded. The box tries again by itself."),
            line("span", "Không tải được trang. Hộp tự thử lại.")
        );
        (document.body || document.documentElement).append(message);
        window.setTimeout(function () {
            window.location.reload();
        }, RETRY_AFTER);
    }

    window.viinBoxStartFailed = fail;

    /* An error of loading does not rise to the document: only the capture phase sees it. */
    document.addEventListener(
        "error",
        function (event) {
            var target = event.target;
            if (target && target.tagName === "SCRIPT") {
                fail();
            }
        },
        true
    );
})();
