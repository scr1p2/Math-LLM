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
const viewPdfButton = document.getElementById('generator-view-pdf');
const pdfViewerController = window.mathLlmPdfViewer.create({
    dialog: document.getElementById('pdf-viewer-dialog'),
    trigger: viewPdfButton,
    onDownload: downloadGeneratedPdf,
});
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
const outputSection = document.getElementById('output-section');
const outputPdfCard = document.getElementById('output-pdf-card');
const outputViewPdf = document.getElementById('output-view-pdf');
const outputDownloadPdf = document.getElementById('output-download-pdf');
const outputViewLatex = document.getElementById('output-view-latex');
const outputDownloadLatex = document.getElementById('output-download-latex');
const outputStatus = document.getElementById('output-status');
const latexViewerDialog = document.getElementById('latex-viewer-dialog');
const latexViewerContent = document.getElementById('latex-viewer-content');
const latexViewerFilename = document.getElementById('latex-viewer-filename');
const latexCopy = document.getElementById('latexcopy');
const latexDownload = document.getElementById('latexdownload');
const latexClose = document.getElementById('latex-close');
const latexCloseFooter = document.getElementById('latex-close-footer');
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
let generatedPdfViewUrl = '';
let generatedPdfFilename = 'mathllm-problems.pdf';
let generationStartedAt = '';
let generatorCompletion = null;
let batchSize = 1;
let completedParts = [];
let savedEntryId = '';
let resumeEntryId = '';
let savedProgress = false;
let activeRequestScope = null;
const saveToolbar = document.getElementById('generator-save-toolbar');
const saveProgressButton = document.getElementById('generator-save-progress');
const saveHistoryButton = document.getElementById('generator-save-history');
const generatorSubmitButton = document.getElementById('generator-submit');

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

function closeLatexViewer() {
    if (!latexViewerDialog) {
        return;
    }
    if (typeof latexViewerDialog.close === 'function' && latexViewerDialog.open) {
        latexViewerDialog.close();
    } else {
        latexViewerDialog.removeAttribute('open');
        latexViewerDialog.classList.remove('is-fallback-open');
    }
}

function openLatexViewer(text, filename = '') {
    if (!latexViewerDialog) {
        return;
    }
    if (latexViewerContent) {
        latexViewerContent.textContent = text || '';
    }
    if (latexViewerFilename) {
        latexViewerFilename.textContent = filename;
        latexViewerFilename.hidden = !filename;
    }
    if (typeof latexViewerDialog.showModal === 'function') {
        try {
            latexViewerDialog.showModal();
        } catch {
            latexViewerDialog.setAttribute('open', '');
            latexViewerDialog.classList.add('is-fallback-open');
        }
    } else {
        latexViewerDialog.setAttribute('open', '');
        latexViewerDialog.classList.add('is-fallback-open');
    }
}

async function copyGeneratedText(target = null) {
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
    if (target) {
        const originalLabel = target.textContent;
        target.textContent = 'Copied!';
        target.disabled = true;
        window.setTimeout(() => {
            target.textContent = originalLabel;
            target.disabled = false;
        }, 1600);
    }
}

function showGeneratorOutputs({ latex, pdfState = 'ready', status = '', filename = '' }) {
    const hasLatex = Boolean(latex && latex.trim());
    setHidden(resultText, true);
    setHidden(copyButton, true);
    setHidden(downloadButton, true);
    setHidden(downloadPdfButton, true);
    setHidden(resultActions, false);
    setHidden(viewPdfButton, true);
    setHidden(outputSection, false);
    if (latexViewerContent) {
        latexViewerContent.textContent = latex || '';
    }
    if (latexViewerFilename) {
        latexViewerFilename.textContent = filename;
        latexViewerFilename.hidden = !filename;
    }
    if (outputViewLatex) {
        outputViewLatex.disabled = !hasLatex;
    }
    if (outputDownloadLatex) {
        outputDownloadLatex.disabled = !hasLatex;
    }
    if (outputPdfCard) {
        outputPdfCard.hidden = pdfState === 'unavailable';
    }
    if (outputViewPdf) {
        outputViewPdf.disabled = pdfState !== 'ready';
    }
    if (outputDownloadPdf) {
        outputDownloadPdf.disabled = pdfState !== 'ready';
    }
    if (outputStatus) {
        outputStatus.textContent = status || '';
        outputStatus.classList.toggle('is-warning', pdfState === 'preparing');
        outputStatus.classList.toggle('is-error', pdfState === 'unavailable');
    }
    if (latexViewerDialog?.open) {
        closeLatexViewer();
    }
}

function resetDisplay() {
    clearStatusLog();
    generatedText = '';
    generatedPdfBlob = null;
    generatedPdfFilename = 'mathllm-problems.pdf';
    generatedPdfViewUrl = '';
    generatorCompletion = null;
    pdfViewerController.reset();
    setHidden(viewPdfButton, true);
    setHidden(downloadPdfButton, true);
    setHidden(outputSection, true);
    if (latexViewerDialog?.open) {
        closeLatexViewer();
    }
    if (latexViewerContent) {
        latexViewerContent.textContent = '';
    }
    if (latexViewerFilename) {
        latexViewerFilename.hidden = true;
    }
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
    resumeEntryId = '';
    savedEntryId = '';
    completedParts = [];
    savedProgress = false;
    // Hide every workflow-only surface so the default menu is the only thing
    // left on screen after an error. The error banner stays visible.
    pdfViewerController.reset();
    setHidden(resultPanel, true);
    setHidden(statusPanel, true);
    setHidden(resultActions, true);
    setHidden(viewPdfButton, true);
    setHidden(outputSection, true);
    if (latexViewerDialog?.open) {
        closeLatexViewer();
    }
    if (latexViewerContent) {
        latexViewerContent.textContent = '';
    }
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
    pdfViewerController.setPdf({
        blob,
        viewUrl: pdfViewUrl,
        filename: generatedPdfFilename,
    });
    if (outputPdfCard) {
        outputPdfCard.hidden = false;
    }
    if (outputViewPdf) {
        outputViewPdf.disabled = false;
    }
    if (outputDownloadPdf) {
        outputDownloadPdf.disabled = false;
    }
    if (outputStatus) {
        outputStatus.textContent = 'PDF ready. Choose how to view or download your problem set.';
        outputStatus.classList.remove('is-warning');
        outputStatus.classList.remove('is-error');
    }
    appendStatus('PDF ready. Use the outputs section above to view or download it.');
}

async function postJson(url, body) {
    const response = await fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken,
        },
        body: JSON.stringify(body),
    });
    let data = {};
    try {
        data = await response.json();
    } catch {
        // Keep the generic error when the response is not JSON.
    }
    if (!response.ok) {
        throw new Error(data.error || 'Could not save this problem set.');
    }
    return data;
}

function generatorInputs() {
    return {
        concepts: checkedConcepts(),
        style: document.querySelector('input[name="style"]:checked')?.value || 'mixed',
        difficulty: document.getElementById('generator-difficulty')?.value || 'medium',
        count: Number(document.getElementById('generator-count')?.value || 1),
        include_solutions: document.getElementById('generator-solutions')?.checked,
        deep_reasoning: Boolean(document.getElementById('generator-deep-reasoning')?.checked),
    };
}

async function saveGenerator(complete) {
    const parts = complete && completedParts.length === 0 && generatedText.trim()
        ? [generatedText]
        : completedParts;
    const body = {
        entry_id: savedEntryId,
        run_id: window.mathLlmRequests?.getRunId?.() || '',
        completed_parts: parts,
        next_batch: parts.length,
        batch_size: batchSize || 1,
        inputs: generatorInputs(),
        metadata: {
            started_at: generationStartedAt,
            client_timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || '',
            deep_reasoning: Boolean(document.getElementById('generator-deep-reasoning')?.checked),
        },
        complete,
    };
    const data = await postJson('/generator/save/', body);
    savedEntryId = data.entry_id;
    return data;
}

async function saveGeneratorProgress() {
    if (!saveToolbar || saveToolbar.dataset.anonymous === 'true') {
        window.alert('Sign in or create an account to save this progress.');
        return null;
    }
    if (completedParts.length === 0) {
        showError('Save progress after the first batch completes.');
        return null;
    }
    const data = await saveGenerator(false);
    savedEntryId = data.entry_id;
    savedProgress = true;
    setHidden(saveToolbar, true);
    activeRequestScope?.abort();
    return data;
}

async function saveGeneratorHistory() {
    if (!saveToolbar || saveToolbar.dataset.anonymous === 'true') {
        window.alert('Sign in or create an account to save this problem set.');
        return null;
    }
    const data = await saveGenerator(true);
    savedEntryId = data.entry_id;
    setHidden(saveToolbar, true);
    return data;
}

async function loadRestore(entryId) {
    const response = await fetch(`/history/${entryId}/resume-data/`);
    if (!response.ok) {
        throw new Error('Could not load this saved problem set.');
    }
    const data = await response.json();
    resumeEntryId = '';
    const inputs = data.inputs || {};
    document.getElementById('generator-deep-reasoning').checked = Boolean((data.metadata || {}).deep_reasoning);
    document.getElementById('generator-difficulty').value = inputs.difficulty || 'medium';
    document.getElementById('generator-count').value = inputs.count || 3;
    document.getElementById('generator-solutions').checked = Boolean(inputs.include_solutions);
    const styleInput = document.querySelector(`input[name="style"][value="${CSS.escape(inputs.style || 'mixed')}"]`);
    if (styleInput) {
        styleInput.checked = true;
    }
    const concepts = new Set(inputs.concepts || []);
    conceptCheckboxes.forEach((checkbox) => {
        checkbox.checked = concepts.has(checkbox.value);
    });
    updateSelectionState();
    completedParts = Array.isArray(data.completed_parts) && data.completed_parts.length
        ? data.completed_parts
        : (data.content ? [data.content] : []);
    generatedText = completedParts.join('\n\n');
    if (resultTitle) {
        resultTitle.textContent = 'Restored problem set';
    }
    setHidden(resultPanel, false);
    showGeneratorOutputs({
        latex: generatedText,
        pdfState: 'unavailable',
        status: 'Restored set. PDF is not available for this saved set; view or download the LaTeX.',
        filename: 'mathllm-problems.tex',
    });
    generatorSubmitButton.textContent = 'Generate problems';
    setHidden(saveToolbar, false);
    appendStatus('Restored the saved problem set. You can edit it and generate again.');
}

async function loadResume(entryId) {
    const response = await fetch(`/history/${entryId}/resume-data/`);
    if (!response.ok) {
        throw new Error('Could not load this saved problem set.');
    }
    const data = await response.json();
    resumeEntryId = data.entry_id;
    savedEntryId = data.entry_id;
    const inputs = data.inputs || {};
    document.getElementById('generator-deep-reasoning').checked = Boolean((data.metadata || {}).deep_reasoning);
    document.getElementById('generator-difficulty').value = inputs.difficulty || 'medium';
    document.getElementById('generator-count').value = inputs.count || 3;
    document.getElementById('generator-solutions').checked = Boolean(inputs.include_solutions);
    const styleInput = document.querySelector(`input[name="style"][value="${CSS.escape(inputs.style || 'mixed')}"]`);
    if (styleInput) {
        styleInput.checked = true;
    }
    const concepts = new Set(inputs.concepts || []);
    conceptCheckboxes.forEach((checkbox) => {
        checkbox.checked = concepts.has(checkbox.value);
    });
    updateSelectionState();
    completedParts = Array.isArray(data.completed_parts) ? data.completed_parts : [];
    generatedText = completedParts.join('\n\n') || data.content || '';
    if (resultTitle) {
        resultTitle.textContent = 'Resuming saved problem set';
    }
    setHidden(resultPanel, false);
    showGeneratorOutputs({
        latex: generatedText,
        pdfState: 'unavailable',
        status: 'Resumed set. PDF is not available for this saved set; view or download the LaTeX.',
        filename: 'mathllm-problems.tex',
    });
    resumeEntryId = data.entry_id;
    generatorSubmitButton.textContent = 'Continue generating';
    setHidden(saveToolbar, false);
    appendStatus('Loaded the saved problem set. Continue when ready.');
}

async function startGeneration() {
    if (!form || !validateSelections()) {
        return;
    }

    hideError();
    generationStartedAt = new Date().toISOString();
    const isResume = Boolean(resumeEntryId);
    if (!isResume) {
        completedParts = [];
        savedEntryId = '';
        savedProgress = false;
        resetDisplay();
    }
    setHidden(formPanel, true);
    setHidden(statusPanel, false);
    setHidden(cancelButton, false);
    setHidden(saveToolbar, false);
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
    activeRequestScope = requestScope;
    try {
        const formData = new FormData(form);
        if (resumeEntryId) {
            formData.append('entry_id', resumeEntryId);
        }
        const endpoint = resumeEntryId ? '/generator/resume/' : generatorEndpoint;
        let streamed;
        startRunNotice(
            isResume ? 'Continuing the saved problem set...' : 'Generating problems...',
        );
        try {
        const response = await streaming.postFormData(
            endpoint,
            formData,
            requestScope.signal,
            csrfToken,
        );

        streamed = await streaming.streamTextResponse(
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
            (text, payload) => {
                if (payload?.batch_size) {
                    batchSize = payload.batch_size;
                }
                updateProgressStatus(text);
            },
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
            {
                onBatchComplete: (payload) => {
                    const text = payload.text || '';
                    if (text && !completedParts.includes(text)) {
                        completedParts.push(text);
                    }
                },
            },
        );
        } finally {
            endRunNotice();
        }

        const { text } = streamed;
        if (!text || !text.trim()) {
            throw new Error('The model returned an empty problem set.');
        }
        if (generatorCompletion?.complete && completedParts.length === 0) {
            completedParts = [text];
        }

        generatedText = text;
        if (resultTitle) {
            resultTitle.textContent = resumeEntryId ? 'Resumed problem set' : 'Generated problem set';
        }
        resultPanel?.setAttribute('aria-busy', 'false');
        if (!generatorCompletion || generatorCompletion.complete !== true) {
            setStatusPill('Incomplete', 'error');
            setStatusMessage(
                'The problem set is incomplete. PDF is unavailable — view or download the partial LaTeX.',
            );
            appendStatus(
                'The model stopped before finishing the problem set, so a PDF was not generated.',
            );
            setHidden(cancelButton, true);
            showGeneratorOutputs({
                latex: text,
                pdfState: 'unavailable',
                status: 'PDF is unavailable for this partial set. You can view or download the partial LaTeX.',
                filename: `${generatedPdfFilename}.tex`,
            });
            announce('Generation incomplete. The problem set may be truncated.');
            return;
        }
        showGeneratorOutputs({
            latex: text,
            pdfState: 'preparing',
            status: 'PDF is being prepared. You can view or download the LaTeX in the meantime.',
            filename: `${generatedPdfFilename}.tex`,
        });
        try {
            await buildPdf(requestScope.signal);
            setStatusMessage('The problem set and PDF are ready.');
        } catch (pdfError) {
            if (pdfError.name === 'AbortError') {
                throw pdfError;
            }
            pdfViewerController.reset();
            showGeneratorOutputs({
                latex: text,
                pdfState: 'unavailable',
                status: pdfError.message || 'PDF is unavailable. You can view or download the LaTeX source.',
                filename: `${generatedPdfFilename}.tex`,
            });
            setStatusMessage(
                'Problem set ready. PDF unavailable — download the LaTeX source instead.',
            );
        }
        setStatusPill('Complete', 'complete');
        setStep('complete');
        setHidden(cancelButton, true);
        announce('Generation complete. The problem set is ready.');
    } catch (error) {
        resultPanel?.setAttribute('aria-busy', 'false');
        setHidden(cancelButton, true);

        if (error.name === 'AbortError') {
            if (savedProgress && savedEntryId) {
                setStatusPill('Saved progress', 'complete');
                showError('Progress saved. Open History to resume this problem set.');
                return;
            }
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
            pdfViewerController.reset();
            setHidden(viewPdfButton, true);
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
    const url = generatedPdfViewUrl || URL.createObjectURL(generatedPdfBlob);
    const link = document.createElement('a');
    link.href = url;
    link.download = generatedPdfFilename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    if (!useViewUrl) {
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
    if (resumeEntryId) {
        resumeEntryId = '';
        savedEntryId = '';
    }
    window.mathLlmRequests.cancel();
});

editButton?.addEventListener('click', restoreForm);
againButton?.addEventListener('click', () => {
    resumeEntryId = '';
    savedEntryId = '';
    completedParts = [];
    savedProgress = false;
    startGeneration();
});
copyButton?.addEventListener('click', copyGeneratedText);
downloadButton?.addEventListener('click', downloadGeneratedText);
downloadPdfButton?.addEventListener('click', downloadGeneratedPdf);
outputViewLatex?.addEventListener('click', () => openLatexViewer(generatedText, `${generatedPdfFilename}.tex`));
outputDownloadLatex?.addEventListener('click', downloadGeneratedText);
outputViewPdf?.addEventListener('click', () => pdfViewerController.open());
outputDownloadPdf?.addEventListener('click', downloadGeneratedPdf);
latexCopy?.addEventListener('click', () => copyGeneratedText(latexCopy));
latexDownload?.addEventListener('click', downloadGeneratedText);
latexClose?.addEventListener('click', closeLatexViewer);
latexCloseFooter?.addEventListener('click', closeLatexViewer);
latexViewerDialog?.addEventListener('close', () => latexViewerDialog.classList.remove('is-fallback-open'));

if (form) {
    form.addEventListener('submit', handleSubmit);
}

saveProgressButton?.addEventListener('click', () => {
    saveGeneratorProgress().catch((error) => {
        showError(error.message || 'Could not save progress.');
    });
});
saveHistoryButton?.addEventListener('click', () => {
    saveGeneratorHistory().catch((error) => {
        showError(error.message || 'Could not save this problem set.');
    });
});

const resumeId = new URLSearchParams(location.search).get('resume');
if (resumeId) {
    loadResume(resumeId).catch((error) => {
        showError(error.message || 'Could not load this saved problem set.');
    });
} else {
    const restoreId = new URLSearchParams(location.search).get('restore');
    if (restoreId) {
        loadRestore(restoreId).catch((error) => {
            showError(error.message || 'Could not load this saved problem set.');
        });
    }
}

if (saveToolbar?.dataset.anonymous === 'true') {
    saveProgressButton?.setAttribute('aria-disabled', 'true');
    saveHistoryButton?.setAttribute('aria-disabled', 'true');
}

updateSelectionState();
applyConceptFilter();
