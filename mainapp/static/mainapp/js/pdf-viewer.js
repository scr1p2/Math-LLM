// Shared floating PDF viewer for the Solver and Generator pages.
(function () {
    'use strict';

    function create(options = {}) {
        const dialog = options.dialog || document.getElementById('pdf-viewer-dialog');
        const trigger = options.trigger || null;
        const frame = dialog?.querySelector('iframe.pdf-viewer') || null;
        const titleElement = dialog?.querySelector('#pdf-viewer-title') || null;
        const filenameElement = dialog?.querySelector('#pdf-viewer-filename') || null;
        const openLink = dialog?.querySelector('#pdf-viewer-open-link') || null;
        const downloadButton = dialog?.querySelector('#pdf-viewer-download') || null;
        const closeButton = dialog?.querySelector('#pdf-viewer-close') || null;
        const loadingElement = dialog?.querySelector('#pdf-viewer-loading') || null;

        if (!dialog || !frame) {
            return {
                setPdf() {},
                open() {},
                close() {},
                toggle() {},
                reset() {},
                isOpen: () => false,
            };
        }

        const defaultTitle = dialog.dataset.defaultTitle || options.defaultTitle || 'PDF';
        const onDownload = typeof options.onDownload === 'function' ? options.onDownload : null;

        let objectUrl = '';
        let sourceUrl = '';
        let filename = '';
        let documentTitle = defaultTitle;
        let hasPdf = false;
        let frameLoaded = false;
        let isDialogOpen = false;
        let restoreFocusOnClose = true;
        let previousFocus = null;

        function setLoadingVisible(visible) {
            if (loadingElement) {
                loadingElement.hidden = !visible;
            }
        }

        function syncTriggerState(expanded) {
            if (trigger) {
                trigger.setAttribute('aria-expanded', String(expanded));
            }
        }

        function updateHeader() {
            if (titleElement) {
                titleElement.textContent = documentTitle;
            }
            if (filenameElement) {
                filenameElement.textContent = filename;
                filenameElement.hidden = !filename;
                filenameElement.title = filename;
            }
            if (openLink) {
                if (sourceUrl) {
                    openLink.href = sourceUrl;
                    openLink.hidden = false;
                } else {
                    openLink.removeAttribute('href');
                    openLink.hidden = true;
                }
            }
            if (downloadButton) {
                downloadButton.hidden = !hasPdf;
            }
        }

        function loadFrame() {
            if (!sourceUrl || frameLoaded || frame.getAttribute('src')) {
                return;
            }
            frame.setAttribute('src', sourceUrl);
        }

        function completeClose() {
            if (!isDialogOpen) {
                return;
            }
            isDialogOpen = false;
            const shouldRestoreFocus = restoreFocusOnClose;
            restoreFocusOnClose = true;
            document.documentElement.classList.remove('pdf-viewer-open');
            dialog.classList.remove('is-fallback-open');
            syncTriggerState(false);

            const focusTarget = previousFocus;
            previousFocus = null;
            if (
                shouldRestoreFocus
                && focusTarget
                && focusTarget.isConnected
                && typeof focusTarget.focus === 'function'
                && focusTarget.getClientRects().length > 0
            ) {
                focusTarget.focus({ preventScroll: true });
            }
        }

        function open() {
            if (!hasPdf || isDialogOpen || dialog.open) {
                return;
            }

            const activeElement = document.activeElement;
            previousFocus = activeElement && activeElement !== document.body
                ? activeElement
                : trigger;
            restoreFocusOnClose = true;
            document.documentElement.classList.add('pdf-viewer-open');

            if (typeof dialog.showModal === 'function') {
                try {
                    dialog.showModal();
                } catch (error) {
                    dialog.setAttribute('open', '');
                    dialog.classList.add('is-fallback-open');
                }
            } else {
                dialog.setAttribute('open', '');
                dialog.classList.add('is-fallback-open');
            }

            isDialogOpen = true;
            syncTriggerState(true);

            if (frameLoaded) {
                setLoadingVisible(false);
            } else {
                setLoadingVisible(true);
                loadFrame();
            }

            const focusTarget = closeButton || dialog;
            window.requestAnimationFrame(() => {
                if (dialog.open && typeof focusTarget.focus === 'function') {
                    focusTarget.focus({ preventScroll: true });
                }
            });
        }

        function close({ restoreFocus = true } = {}) {
            if (!isDialogOpen && !dialog.open) {
                return;
            }
            restoreFocusOnClose = restoreFocus;
            if (typeof dialog.close === 'function' && dialog.open) {
                dialog.close();
                completeClose();
            } else {
                dialog.removeAttribute('open');
                completeClose();
            }
        }

        function toggle() {
            if (isDialogOpen || dialog.open) {
                close();
            } else {
                open();
            }
        }

        function reset() {
            close({ restoreFocus: false });
            if (objectUrl) {
                URL.revokeObjectURL(objectUrl);
                objectUrl = '';
            }
            sourceUrl = '';
            filename = '';
            documentTitle = defaultTitle;
            hasPdf = false;
            frameLoaded = false;
            frame.removeAttribute('src');
            setLoadingVisible(false);
            updateHeader();
            syncTriggerState(false);
        }

        function setPdf({ blob = null, viewUrl = '', filename: nextFilename = '', title = '' } = {}) {
            if (objectUrl) {
                URL.revokeObjectURL(objectUrl);
                objectUrl = '';
            }

            const nextViewUrl = viewUrl || '';
            sourceUrl = nextViewUrl;
            if (!sourceUrl && blob) {
                objectUrl = URL.createObjectURL(blob);
                sourceUrl = objectUrl;
            }

            filename = nextFilename || '';
            documentTitle = title || defaultTitle;

            if (!sourceUrl) {
                reset();
                return;
            }

            hasPdf = true;
            frameLoaded = false;
            frame.removeAttribute('src');
            updateHeader();

            if (isDialogOpen || dialog.open) {
                setLoadingVisible(true);
                loadFrame();
            } else {
                setLoadingVisible(false);
            }
        }

        function triggerFallbackDownload() {
            if (!sourceUrl) {
                return;
            }
            const link = document.createElement('a');
            link.href = sourceUrl;
            link.download = filename || 'document.pdf';
            document.body.appendChild(link);
            link.click();
            link.remove();
        }

        trigger?.addEventListener('click', (event) => {
            event.preventDefault();
            toggle();
        });

        closeButton?.addEventListener('click', () => {
            close();
        });

        downloadButton?.addEventListener('click', () => {
            if (onDownload) {
                onDownload();
            } else {
                triggerFallbackDownload();
            }
        });

        dialog.addEventListener('close', completeClose);

        dialog.addEventListener('cancel', () => {
            restoreFocusOnClose = true;
        });

        dialog.addEventListener('click', (event) => {
            if (event.target === dialog) {
                close();
            }
        });

        frame.addEventListener('load', () => {
            if (!sourceUrl || !frame.getAttribute('src')) {
                return;
            }
            frameLoaded = true;
            setLoadingVisible(false);
        });

        return {
            setPdf,
            open,
            close,
            toggle,
            reset,
            isOpen: () => isDialogOpen,
        };
    }

    window.mathLlmPdfViewer = { create };
})();
