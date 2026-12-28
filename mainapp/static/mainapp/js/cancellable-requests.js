(() => {
    const activeControllers = new Set();
    let activeRunId = '';

    function getCsrfToken() {
        return document.querySelector('[name="csrfmiddlewaretoken"]')?.value
            || document.querySelector('meta[name="csrf-token"]')?.content
            || '';
    }

    function shutdownActiveRun() {
        const runId = activeRunId;
        if (!runId) {
            return;
        }
        const csrfToken = getCsrfToken();
        if (!csrfToken) {
            return;
        }
        const body = new FormData();
        body.append('csrfmiddlewaretoken', csrfToken);
        body.append('run_id', runId);
        const sent = navigator.sendBeacon
            ? navigator.sendBeacon('/runs/cancel/', body)
            : false;
        if (!sent && typeof navigator.fetch === 'function') {
            navigator.fetch('/runs/cancel/', {
                method: 'POST',
                body,
                credentials: 'same-origin',
                keepalive: true,
            });
        }
    }

    function cancelPendingRequests() {
        shutdownActiveRun();
        for (const controller of activeControllers) {
            controller.abort();
        }
        activeControllers.clear();
    }

    function begin() {
        const controller = new AbortController();
        activeControllers.add(controller);
        let finished = false;

        return {
            signal: controller.signal,
            abort() {
                controller.abort();
            },
            finish() {
                if (!finished) {
                    activeControllers.delete(controller);
                    finished = true;
                }
            },
        };
    }

    window.mathLlmRequests = {
        begin,
        cancel: cancelPendingRequests,
        setRunId(runId) {
            activeRunId = runId || '';
        },
        getRunId() {
            return activeRunId;
        },
        clearRunId() {
            activeRunId = '';
        },
        shutdownActiveRun,
    };

    document.addEventListener('click', (event) => {
        if (event.target instanceof Element && event.target.closest('[data-cancel-pending-requests]')) {
            cancelPendingRequests();
        }
    }, true);
    window.addEventListener('pagehide', cancelPendingRequests);
})();
