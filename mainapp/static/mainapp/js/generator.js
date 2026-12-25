// Drive the problem generator form and its server-sent event stream.
const streaming = window.mathLlmStreaming;
// The CSS tooltip uses data-tooltip; drop the native title fallback so both
// tooltips do not appear at once after the script initializes.
document.querySelectorAll('button[data-tooltip][title]').forEach((button) => {
    button.removeAttribute('title');
});
const form = document.getElementById('generator-form');
const generatorEndpoint = form ? form.action : '';
const formPanel = document.getElementById('feature-form-panel');
const statusPanel = document.getElementById('feature-status-panel');
const statusLog = document.getElementById('status-log');
const statusPill = document.getElementById('status-pill');
const statusMessage = document.getElementById('status-message');
const statusAnnouncer = document.getElementById('status-announcer');
const resultPanel = document.getElementById('feature-result-panel');
const resultTitle = document.getElementById('result-title');
const resultText = document.getElementById('result-text');
const resultActions = document.getElementById('result-actions');
const pdfViewer = document.getElementById('generator-pdf-viewer');
const viewPdfButton = document.getElementById('generator-view-pdf');
const errorBanner = document.getElementById('feature-error-banner');
const cancelButton = document.getElementById('generator-cancel');
const conceptSearch = document.getElementById('concept-search');
const conceptClear = document.getElementById('concept-clear');
const conceptSelectedCount = document.getElementById('concept-selected-count');
const conceptLimitMessage = document.getElementById('concept-limit-message');
const conceptNoResults = document.getElementById('concept-no-results');
const copyButton = document.getElementById('result-copy');
const downloadButton = document.getElementById('result-download');
const downloadPdfButton = document.getElementById('result-download-pdf');
const editButton = document.getElementById('result-edit');
const againButton = document.getElementById('result-again');
const generatorPdfEndpoint = form?.dataset.pdfUrl || '';
const workflowSteps = Array.from(document.querySelectorAll('[data-workflow-step]'));
const conceptCheckboxes = form
    ? Array.from(form.querySelectorAll('input[name="concepts"]'))
    : [];
const conceptGroups = Array.from(document.querySelectorAll('.concept-group'));
const selectAllButtons = Array.from(document.querySelectorAll('.concept-select-all'));
const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';
const maxConcepts = Number(form?.dataset.maxConcepts || 20);
const maxProblems = Number(form?.dataset.maxProblems || 10);
const setHidden = streaming.setHidden;
const status = streaming.createStatusController({
    log: statusLog,
    pill: statusPill,
    steps: workflowSteps,
    message: statusMessage,
    announcer: statusAnnouncer,
});

let generatedText = '';
let generatedPdfBlob = null;
let generatedPdfUrl = '';
let generatedPdfViewUrl = '';
let generatedPdfFilename = 'mathllm-problems.pdf';
let generatedPdfLoaded = false;
let generationStartedAt = '';
let generatorCompletion = null;

function announce(text) {
    status.announce(text);
}

function clearStatusLog() {
    status.clearLog();
}

function appendStatus(text) {
    status.append(text);
}

function updateProgressStatus(text) {
    status.updateProgress(text);
}

function setStatusPill(label, state = '') {
    status.setPill(label, state);
}

function setStatusMessage(text) {
    status.setMessage(text);
}

function setStep(activeStep) {
    status.setStep(activeStep);
}

function showError(message) {
    if (!errorBanner) {
        return;
    }
    errorBanner.textContent = message;
    setHidden(errorBanner, false);
    errorBanner.focus?.();
}

function hideError() {
    if (!errorBanner) {
        return;
    }
    errorBanner.textContent = '';
    setHidden(errorBanner, true);
}

function checkedConcepts() {
    return conceptCheckboxes.filter((checkbox) => checkbox.checked);
}

function groupCheckboxes(group, visibleOnly = false) {
    if (!group) {
        return [];
    }
    return Array.from(group.querySelectorAll('input[name="concepts"]'))
        .filter((checkbox) => !visibleOnly || !checkbox.closest('.generator-checkbox')?.hidden);
}

function updateSelectionState() {
    const selected = checkedConcepts().length;
    const atLimit = selected >= maxConcepts;

    if (conceptSelectedCount) {
        conceptSelectedCount.textContent = String(selected);
    }

    conceptCheckboxes.forEach((checkbox) => {
        checkbox.disabled = !checkbox.checked && atLimit;
    });

    if (conceptLimitMessage) {
        conceptLimitMessage.hidden = !atLimit;
        conceptLimitMessage.textContent = atLimit
            ? `You can select up to ${maxConcepts} concepts. Deselect one to choose another.`
            : '';
    }

    if (conceptClear) {
        conceptClear.disabled = selected === 0;
    }

    selectAllButtons.forEach((button) => {
        const group = document.getElementById(button.dataset.conceptGroup);
        const checkboxes = groupCheckboxes(group, true);
        const allChecked = checkboxes.length > 0
            && checkboxes.every((checkbox) => checkbox.checked);

        button.textContent = allChecked ? 'Clear all' : 'Select all';
        button.setAttribute('aria-pressed', String(allChecked));
        button.disabled = !allChecked && atLimit;
    });
}

function applyConceptFilter() {
    const query = (conceptSearch?.value || '').trim().toLowerCase();
    let visibleCount = 0;

    conceptGroups.forEach((group) => {
        let visibleInGroup = 0;
        group.querySelectorAll('.generator-checkbox').forEach((label) => {
            const matches = !query
                || (label.dataset.conceptLabel || '').includes(query);
            label.hidden = !matches;
            if (matches) {
                visibleInGroup += 1;
            }
        });
        group.hidden = visibleInGroup === 0;
        visibleCount += visibleInGroup;
    });

    if (conceptNoResults) {
        conceptNoResults.hidden = visibleCount > 0;
    }

    updateSelectionState();
}

function resetDisplay() {
    clearStatusLog();
    generatedText = '';
    generatedPdfBlob = null;
    generatedPdfFilename = 'mathllm-problems.pdf';
    generatedPdfViewUrl = '';
    generatedPdfLoaded = false;
    generatorCompletion = null;
    if (generatedPdfUrl) {
        URL.revokeObjectURL(generatedPdfUrl);
        generatedPdfUrl = '';
    }
    if (pdfViewer) {
        pdfViewer.removeAttribute('src');
    }
    setHidden(pdfViewer, true);
    setHidden(viewPdfButton, true);
    resetViewPdfButton();
    setHidden(downloadPdfButton, true);
    if (resultText) {
        resultText.textContent = '';
    }
    if (resultTitle) {
        resultTitle.textContent = 'Generated problem set';
    }
    setHidden(resultActions, true);
    setHidden(resultPanel, true);
    setStep('');
    setStatusPill('Working');
    setStatusMessage('Preparing the generator...');
    hideError();
}

function returnToMenu() {
    // Hide every workflow-only surface so the default menu is the only thing
    // left on screen after an error. The error banner stays visible.
    setHidden(resultPanel, true);
    setHidden(statusPanel, true);
    setHidden(resultActions, true);
    setHidden(viewPdfButton, true);
    resetViewPdfButton();
    setHidden(cancelButton, true);
    setHidden(formPanel, false);
    setStatusPill('', '');
    setStep('');
    setStatusMessage('');
}

function validateSelections() {
    if (checkedConcepts().length === 0) {
        showError('Select at least one mathematics concept.');
        conceptSearch?.focus();
        return false;
    }

    const countInput = form?.querySelector('#generator-count');
    const count = Number(countInput?.value);
    if (!Number.isInteger(count) || count < 1 || count > maxProblems) {
        showError(`Choose between 1 and ${maxProblems} problems.`);
        countInput?.focus();
        return false;
    }

    return true;
}

async function buildPdf(signal) {
    if (!generatedText.trim() || !generatorPdfEndpoint) {
        return;
    }

    setStep('pdf');
    setStatusPill('PDF', 'pdf');
    setStatusPill('Rendering PDF', 'pdf');
    setStep('pdf');
    setStatusMessage('Formatting the problem set into a PDF...');
    appendStatus('Formatting the generated problems into a PDF document...');

    const formData = form ? new FormData(form) : new FormData();
    formData.set('problems', generatedText);
    formData.set('generation_complete', 'true');
    if (generatorCompletion?.result_token) {
        formData.set('result_token', generatorCompletion.result_token);
    }
    formData.set('started_at', generationStartedAt);
    formData.set(
        'client_timezone',
        Intl.DateTimeFormat().resolvedOptions().timeZone || '',
    );
    formData.set(
        'include_solutions',
        document.getElementById('generator-solutions')?.checked ? 'on' : '',
    );
    const response = await streaming.postFormData(
        generatorPdfEndpoint,
        formData,
        signal,
        csrfToken,
    );

    if (!response.ok) {
        let message = 'The PDF could not be generated.';
        try {
            const data = await response.json();
            message = data.error || message;
            if (data.filename) {
                generatedPdfFilename = data.filename;
            }
        } catch (error) {
            // Keep the generic message when the response is not JSON.
        }
        throw new Error(message);
    }

    generatedPdfFilename = streaming.filenameFromResponse(response)
        || generatedPdfFilename;
    const pdfViewUrl = response.headers.get('X-MathLLM-View-URL') || '';

    const blob = await response.blob();
    if (!blob.size) {
        throw new Error('The generator returned an empty PDF.');
    }

    generatedPdfBlob = blob;
    generatedPdfViewUrl = pdfViewUrl;
    generatedPdfLoaded = false;
    if (pdfViewUrl) {
        generatedPdfUrl = pdfViewUrl;
    } else {
        generatedPdfUrl = URL.createObjectURL(blob);
    }
    setHidden(pdfViewer, true);
    setHidden(viewPdfButton, false);
    resetViewPdfButton();
    setHidden(downloadPdfButton, false);
    appendStatus(
        'PDF ready. Use View PDF in the bottom-right corner or Download PDF to save it.',
    );
}

function resetViewPdfButton() {
    if (!viewPdfButton) {
        return;
    }
    viewPdfButton.textContent = 'View PDF';
    viewPdfButton.setAttribute('aria-expanded', 'false');
}

function toggleGeneratedPdf() {
    if (!pdfViewer || (!generatedPdfBlob && !generatedPdfViewUrl)) {
        return;
    }

    const isHidden = pdfViewer.classList.contains('hidden');
    if (!isHidden) {
        setHidden(pdfViewer, true);
        resetViewPdfButton();
        return;
    }

    if (!generatedPdfLoaded) {
        pdfViewer.src = generatedPdfUrl;
        generatedPdfLoaded = true;
    }
    setHidden(pdfViewer, false);
    if (viewPdfButton) {
        viewPdfButton.textContent = 'Hide PDF';
        viewPdfButton.setAttribute('aria-expanded', 'true');
    }
    pdfViewer.scrollIntoView({ behavior: 'smooth', block: 'start' });
    announce('PDF shown.');
}

async function startGeneration() {
    if (!form || !validateSelections()) {
        return;
    }

    hideError();
    generationStartedAt = new Date().toISOString();
    setHidden(formPanel, true);
    setHidden(statusPanel, false);
    setHidden(cancelButton, false);
    resetDisplay();
    setHidden(resultPanel, false);
    resultPanel?.setAttribute('aria-busy', 'true');
    setStatusPill('Generating', 'generating');
    setStep('choose');
    setStatusMessage('Sending the selected concepts and style to the model...');
    appendStatus('Sending the selected concepts and style to the model...');
    setStep('generate');
    announce('Generating problems.');
    if (cancelButton) {
        cancelButton.disabled = false;
    }
    if (resultTitle) {
        resultTitle.textContent = 'Generating problem set...';
    }

    const requestScope = window.mathLlmRequests.begin();
    try {
        const formData = new FormData(form);
        const response = await streaming.postFormData(
            generatorEndpoint,
            formData,
            requestScope.signal,
            csrfToken,
        );

        const streamed = await streaming.streamTextResponse(
            response,
            (chunk) => {
                generatedText += chunk;
                if (resultText) {
                    resultText.textContent = generatedText;
                    resultText.scrollTop = resultText.scrollHeight;
                }
                setStatusMessage('The model is streaming the problem set.');
            },
            appendStatus,
            updateProgressStatus,
            null,
            (completion) => {
                generatorCompletion = completion;
            },
            (replacement) => {
                generatedText = replacement;
                if (resultText) {
                    resultText.textContent = replacement;
                    resultText.scrollTop = resultText.scrollHeight;
                }
            },
        );

        const { text } = streamed;
        if (!text || !text.trim()) {
            throw new Error('The model returned an empty problem set.');
        }

        generatedText = text;
        if (resultText) {
            resultText.textContent = text;
        }
        if (resultTitle) {
            resultTitle.textContent = 'Generated problem set';
        }
        resultPanel?.setAttribute('aria-busy', 'false');
        if (!generatorCompletion || generatorCompletion.complete !== true) {
            setStatusPill('Incomplete', 'error');
            setStatusMessage(
                'The problem set is incomplete. Download the LaTeX source or try again.',
            );
            appendStatus(
                'The model stopped before finishing the problem set, so a PDF was not generated.',
            );
            setHidden(cancelButton, true);
            setHidden(resultActions, false);
            setHidden(downloadPdfButton, true);
            setHidden(viewPdfButton, true);
            resetViewPdfButton();
            announce('Generation incomplete. The problem set may be truncated.');
            return;
        }
        try {
            await buildPdf(requestScope.signal);
            setStatusMessage('The problem set and PDF are ready.');
        } catch (pdfError) {
            if (pdfError.name === 'AbortError') {
                throw pdfError;
            }
            setHidden(pdfViewer, true);
            setHidden(downloadPdfButton, true);
            setHidden(viewPdfButton, true);
            resetViewPdfButton();
            appendStatus(pdfError.message);
            setStatusMessage(
                'Problem set ready. PDF unavailable — download the LaTeX source instead.',
            );
        }
        setStatusPill('Complete', 'complete');
        setStep('complete');
        setHidden(cancelButton, true);
        setHidden(resultActions, false);
        announce('Generation complete. The problem set is ready.');
    } catch (error) {
        resultPanel?.setAttribute('aria-busy', 'false');
        setHidden(cancelButton, true);

        if (error.name === 'AbortError') {
            returnToMenu();
            showError('Generation cancelled.');
            return;
        }

        const errorMessage = error instanceof TypeError
            ? 'Could not reach the generator server. Check that the Django server is running and try again.'
            : error.message || 'Something went wrong while generating problems.';
        const incompleteCodes = [
            'INCOMPLETE_GENERATION',
            'INCOMPLETE_STREAM',
            'incomplete_stream',
            'completion_marker_missing',
            'empty_output',
        ];

        if (incompleteCodes.includes(error.code) && generatedText.trim()) {
            setStatusPill('Incomplete', 'error');
            setStatusMessage(
                'The problem set is incomplete. Download the LaTeX source or try again.',
            );
            appendStatus(
                'The model stopped before finishing the problem set, so a PDF was not generated.',
            );
            setHidden(resultPanel, false);
            setHidden(resultActions, false);
            setHidden(downloadPdfButton, true);
            setHidden(viewPdfButton, true);
            resetViewPdfButton();
            setHidden(cancelButton, true);
            showError(errorMessage);
            announce('Generation incomplete. The problem set may be truncated.');
            return;
        }

        returnToMenu();
        showError(errorMessage);
    } finally {
        requestScope.finish();
    }
}

function handleSubmit(event) {
    event.preventDefault();
    startGeneration();
}

function restoreForm() {
    returnToMenu();
    hideError();
    conceptSearch?.focus();
}

async function copyGeneratedText() {
    if (!generatedText) {
        return;
    }

    try {
        await navigator.clipboard.writeText(generatedText);
    } catch (error) {
        const helper = document.createElement('textarea');
        helper.value = generatedText;
        helper.setAttribute('readonly', '');
        helper.style.position = 'fixed';
        helper.style.opacity = '0';
        document.body.appendChild(helper);
        helper.select();
        document.execCommand('copy');
        helper.remove();
    }

    if (copyButton) {
        const originalLabel = copyButton.textContent;
        copyButton.textContent = 'Copied!';
        copyButton.disabled = true;
        window.setTimeout(() => {
            copyButton.textContent = originalLabel;
            copyButton.disabled = false;
        }, 1600);
    }
    announce('Problem set copied to the clipboard.');
}

function downloadGeneratedText() {
    if (!generatedText) {
        return;
    }

    const blob = new Blob([generatedText], { type: 'application/x-tex' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = generatedPdfFilename.replace(/\.pdf$/i, '.tex');
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
    announce('Problem set download started.');
}

function downloadGeneratedPdf() {
    if (!generatedPdfBlob && !generatedPdfViewUrl) {
        return;
    }

    const useViewUrl = Boolean(generatedPdfViewUrl);
    const url = generatedPdfViewUrl
        || generatedPdfUrl
        || URL.createObjectURL(generatedPdfBlob);
    const link = document.createElement('a');
    link.href = url;
    link.download = generatedPdfFilename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    if (!useViewUrl && !generatedPdfUrl) {
        window.setTimeout(() => URL.revokeObjectURL(url), 0);
    }
    announce('PDF download started.');
}

selectAllButtons.forEach((button) => {
    button.addEventListener('click', () => {
        const group = document.getElementById(button.dataset.conceptGroup);
        const checkboxes = groupCheckboxes(group, true);
        const allChecked = checkboxes.length > 0
            && checkboxes.every((checkbox) => checkbox.checked);

        if (allChecked) {
            checkboxes.forEach((checkbox) => {
                checkbox.checked = false;
            });
        } else {
            let remaining = maxConcepts - checkedConcepts().length;
            checkboxes.forEach((checkbox) => {
                if (!checkbox.checked && remaining > 0) {
                    checkbox.checked = true;
                    remaining -= 1;
                }
            });
        }
        updateSelectionState();
    });
});

conceptCheckboxes.forEach((checkbox) => {
    checkbox.addEventListener('change', updateSelectionState);
});

conceptSearch?.addEventListener('input', applyConceptFilter);
conceptClear?.addEventListener('click', () => {
    conceptCheckboxes.forEach((checkbox) => {
        checkbox.checked = false;
    });
    updateSelectionState();
    announce('All concepts cleared.');
});

cancelButton?.addEventListener('click', () => {
    cancelButton.disabled = true;
    setStatusPill('Stopping', 'cancelling');
    setStatusMessage('Stopping generation...');
    announce('Stopping generation.');
    window.mathLlmRequests.cancel();
});

editButton?.addEventListener('click', restoreForm);
againButton?.addEventListener('click', startGeneration);
copyButton?.addEventListener('click', copyGeneratedText);
downloadButton?.addEventListener('click', downloadGeneratedText);
viewPdfButton?.addEventListener('click', toggleGeneratedPdf);
downloadPdfButton?.addEventListener('click', downloadGeneratedPdf);

if (form) {
    form.addEventListener('submit', handleSubmit);
}

updateSelectionState();
applyConceptFilter();
