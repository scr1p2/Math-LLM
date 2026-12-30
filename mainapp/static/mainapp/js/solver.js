// Drive the two-mode solver: typed or image problems, branch/technique
// selection, model validation, streaming solution, and PDF export.
const streaming = window.mathLlmStreaming;
// The CSS tooltip uses data-tooltip; drop the native title fallback so both
// tooltips do not appear at once after the script initializes.
document.querySelectorAll('button[data-tooltip][title]').forEach((button) => {
    button.removeAttribute('title');
});
const form = document.getElementById('solver-form');
const solverEndpoint = form ? form.action : '';
const formPanel = document.getElementById('feature-form-panel') || document.getElementById('solver-form-panel');
const loadingScreen = document.getElementById('feature-loading-screen') || document.getElementById('loading-screen');
const loadingTitle = document.getElementById('loading-title');
const loadingMessage = document.getElementById('loading-message');
const cancelButton = document.getElementById('solver-cancel');
const imageOutputPanel = document.getElementById('image-output-panel');
const imageOutput = document.getElementById('image-output');
const solutionOutputPanel = document.getElementById('solution-output-panel');
const solutionOutput = document.getElementById('solution-output');
const reasoningOutputPanel = document.getElementById('reasoning-output-panel');
const reasoningOutput = document.getElementById('reasoning-output');
const techniqueTrackerPanel = document.getElementById('technique-tracker-panel');
const techniqueList = document.getElementById('technique-list');
const techniqueTrackerSource = document.getElementById('technique-tracker-source');
const guidanceForm = document.getElementById('solver-guidance-form');
const guidanceInput = document.getElementById('solver-guidance-input');
const guidanceSubmit = document.getElementById('solver-guidance-submit');
const guidanceStatus = document.getElementById('solver-guidance-status');
const guidanceCount = document.getElementById('solver-guidance-count');
const resultPanel = document.getElementById('feature-result-panel') || document.getElementById('result-panel');
const resultText = document.getElementById('result-text');
const resultTitle = document.getElementById('result-title');
const resultActions = document.getElementById('solver-result-actions');
const resultCopy = document.getElementById('solver-result-copy');
const resultDownload = document.getElementById('solver-result-download');
const resultDownloadPdf = document.getElementById('solver-result-download-pdf');
const viewPdfButton = document.getElementById('solver-view-pdf');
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
const saveToolbar = document.getElementById('solver-save-toolbar');
const saveProgressButton = document.getElementById('solver-save-progress');
const saveHistoryButton = document.getElementById('solver-save-history');
const solveSubmitButton = document.getElementById('solver-submit');
const pdfViewerController = window.mathLlmPdfViewer.create({
    dialog: document.getElementById('pdf-viewer-dialog'),
    trigger: viewPdfButton,
    onDownload: downloadSolutionPdf,
});
const statusPanel = document.getElementById('feature-status-panel') || document.getElementById('status-panel');
const guidanceUrl = guidanceForm?.dataset.guidanceUrl || statusPanel?.dataset.guidanceUrl || '';
const statusLog = document.getElementById('status-log');
const statusPill = document.getElementById('status-pill');
const solverSteps = Array.from(document.querySelectorAll('[data-solver-step]'));
const readingStep = document.querySelector('[data-solver-step="reading"]');
const errorBanner = document.getElementById('feature-error-banner') || document.getElementById('error-banner');
const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

const modeInputs = Array.from(document.querySelectorAll('input[name="mode"]'));
const textPanel = document.getElementById('solver-text-panel');
const imagePanel = document.getElementById('solver-image-panel');
const problemInput = document.getElementById('solver-problem');
const problemCount = document.getElementById('solver-problem-count');
const fileInput = document.getElementById('fileInput');
const imagePreview = document.getElementById('solver-image-preview');
const imageThumb = document.getElementById('solver-image-thumb');
const imageName = document.getElementById('solver-image-name');
const imageSize = document.getElementById('solver-image-size');
const branchSelect = document.getElementById('solver-branch');
const techniqueContainer = document.getElementById('solver-techniques');
const techniqueCount = document.getElementById('solver-technique-count');
const techniqueHelp = document.getElementById('solver-technique-help');
const notesInput = document.getElementById('solver-additional-technique');
const branches = JSON.parse(document.getElementById('solver-branches')?.textContent || '{}');

const maxTechniques = Number(form?.dataset.maxTechniques || 5);
const maxProblemChars = Number(form?.dataset.maxProblemChars || 4000);
const minProblemChars = 10;
const maxImageBytes = 15 * 1024 * 1024;
const guidanceMaxLength = guidanceInput?.maxLength
    ? Number(guidanceInput.maxLength)
    : 500;

const setHidden = streaming.setHidden;
const status = streaming.createStatusController({
    log: statusLog,
    pill: statusPill,
    steps: solverSteps,
    message: loadingMessage,
});

const loadingStates = {
    reading: {
        title: 'Reading the image...',
        message: 'We are extracting the math problem from your image.',
    },
    validating: {
        title: 'Checking the problem...',
        message: 'The model is verifying that this is a math problem.',
    },
    solving: {
        title: 'Solving the problem...',
        message: 'The model is working through the solution step by step.',
    },
    generatingPdf: {
        title: 'Generating your PDF...',
        message: 'The solution is complete. We are formatting it into a PDF.',
    },
};

let currentMode = 'text';
let workflowStartedAt = '';
let solutionPdfViewUrl = '';
let imagePreviewUrl = '';
let currentSolutionLatex = '';
let solutionPdfBlob = null;
let solutionPdfFilename = 'solution.pdf';
let currentProblem = '';
let solverCompletion = null;
let activeRunId = '';
let savedEntryId = '';
let resumeEntryId = '';
let savedProgress = false;
let activeRequestScope = null;
let savingProgress = false;
let solvingActive = false;
let guidanceInFlight = false;
const techniqueStates = new Map();
const defaultGuidanceStatus = 'Guidance is applied at the next step using the reasoning and draft so far.';
const techniqueStateLabels = {
    trying: 'Trying',
    worked: 'Worked',
    abandoned: 'Abandoned',
};

function setLoadingState(state) {
    const current = loadingStates[state] || loadingStates.validating;
    loadingTitle.textContent = current.title;
    loadingMessage.textContent = current.message;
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

function setSolverStep(activeStep) {
    status.setStep(activeStep);
}

function showStatusPanel() {
    setHidden(statusPanel, false);
}

function hideStatusPanel() {
    setHidden(statusPanel, true);
}

function hideErrorBanner() {
    errorBanner.textContent = '';
    setHidden(errorBanner, true);
}

function showErrorBanner(message) {
    errorBanner.textContent = message;
    setHidden(errorBanner, false);
    errorBanner.focus?.();
}

function captureRunId(payload) {
    if (payload?.run_id) {
        activeRunId = payload.run_id;
    }
}

function setGuidanceStatus(text, isError = false) {
    if (!guidanceStatus) {
        return;
    }
    guidanceStatus.textContent = text;
    guidanceStatus.classList.toggle('is-error', isError);
}

function updateGuidanceCount() {
    if (!guidanceCount || !guidanceInput) {
        return;
    }
    const length = guidanceInput.value.length;
    guidanceCount.textContent = `${length} / ${guidanceMaxLength}`;
    guidanceCount.classList.toggle('is-near-limit', length >= guidanceMaxLength - 20);
}

function refreshGuidanceSubmit() {
    if (!guidanceSubmit) {
        return;
    }
    const enabled = solvingActive && !guidanceInFlight;
    guidanceSubmit.disabled = !enabled;
    guidanceSubmit.classList.toggle('is-sending', guidanceInFlight);
    guidanceSubmit.textContent = guidanceInFlight ? 'Sending...' : 'Send guidance';
    guidanceSubmit.setAttribute('aria-busy', guidanceInFlight ? 'true' : 'false');
    if (guidanceInput) {
        guidanceInput.disabled = !solvingActive;
    }
}

function startGuidanceComposer() {
    if (!guidanceForm || !guidanceUrl) {
        return;
    }
    solvingActive = true;
    setHidden(guidanceForm, false);
    guidanceInFlight = false;
    refreshGuidanceSubmit();
    updateGuidanceCount();
    setGuidanceStatus(defaultGuidanceStatus);
}

function stopGuidanceComposer() {
    solvingActive = false;
    refreshGuidanceSubmit();
    setHidden(guidanceForm, true);
}

function resetGuidanceComposer() {
    stopGuidanceComposer();
    activeRunId = '';
    if (guidanceInput) {
        guidanceInput.value = '';
    }
    guidanceInFlight = false;
    refreshGuidanceSubmit();
    updateGuidanceCount();
    setGuidanceStatus(defaultGuidanceStatus);
}

function resetReasoningOutput() {
    if (reasoningOutput) {
        reasoningOutput.textContent = '';
    }
    setHidden(reasoningOutputPanel, true);
}

function handleReasoningDelta(delta) {
    if (!reasoningOutput || !delta) {
        return;
    }
    setHidden(reasoningOutputPanel, false);
    reasoningOutput.textContent += delta;
    reasoningOutput.scrollTop = reasoningOutput.scrollHeight;
}

function resetTechniqueTracker() {
    techniqueStates.clear();
    if (techniqueList) {
        techniqueList.innerHTML = '';
    }
    if (techniqueTrackerSource) {
        techniqueTrackerSource.textContent = '';
    }
    setHidden(techniqueTrackerPanel, true);
}

function renderTechniqueTracker() {
    if (!techniqueList || !techniqueTrackerPanel) {
        return;
    }
    techniqueList.innerHTML = '';
    let sawModel = false;
    let sawDerived = false;
    techniqueStates.forEach((entry, name) => {
        const item = document.createElement('li');
        item.className = `technique-item is-${entry.state}`;

        const heading = document.createElement('span');
        heading.className = 'technique-item-heading';

        const nameElement = document.createElement('span');
        nameElement.className = 'technique-name';
        nameElement.textContent = name;

        const stateElement = document.createElement('span');
        stateElement.className = 'technique-state';
        stateElement.textContent = techniqueStateLabels[entry.state] || entry.state;

        heading.append(nameElement, stateElement);
        item.appendChild(heading);

        if (entry.note) {
            const note = document.createElement('span');
            note.className = 'technique-note';
            note.textContent = entry.note;
            item.appendChild(note);
        }
        if (entry.source === 'derived') {
            sawDerived = true;
            const origin = document.createElement('span');
            origin.className = 'technique-origin';
            origin.textContent = 'Derived from the final solution';
            item.appendChild(origin);
        } else {
            sawModel = true;
        }
        techniqueList.appendChild(item);
    });

    if (techniqueTrackerSource) {
        if (sawDerived && !sawModel) {
            techniqueTrackerSource.textContent = 'Derived after solving';
        } else {
            techniqueTrackerSource.textContent = 'Reported during reasoning';
        }
    }
    if (techniqueStates.size) {
        setHidden(techniqueTrackerPanel, false);
    }
}

function handleTechniqueEvent(payload) {
    if (!payload?.name || !payload?.state) {
        return;
    }
    techniqueStates.set(payload.name, {
        state: payload.state,
        note: payload.note || '',
        source: payload.source || 'model',
    });
    renderTechniqueTracker();
}

function resetResultDisplay() {
    resultText.textContent = '';
    setHidden(resultText, true);
    setHidden(resultActions, true);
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
    pdfViewerController.reset();
    setHidden(viewPdfButton, true);
    setHidden(resultActions, true);
    currentSolutionLatex = '';
    solutionPdfBlob = null;
    solutionPdfFilename = 'solution.pdf';
    solutionPdfViewUrl = '';
    solverCompletion = null;
    resultTitle.textContent = 'LLM response';
    clearStatusLog();
    imageOutput.textContent = '';
    solutionOutput.textContent = '';
    resetReasoningOutput();
    resetTechniqueTracker();
    resetGuidanceComposer();
    setHidden(imageOutputPanel, true);
    setHidden(solutionOutputPanel, true);
    hideStatusPanel();
    hideErrorBanner();
    setSolverStep('');
    setStatusPill('Working');
}

function showResult() {
    setHidden(loadingScreen, true);
    setHidden(resultPanel, false);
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

function showSolverOutputs({ latex, pdfState = 'ready', status = '', filename = '' }) {
    const hasLatex = Boolean(latex && latex.trim());
    setHidden(resultText, true);
    setHidden(resultActions, true);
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

function showPdfResult(blob, filename, viewUrl = '') {
    if (!blob.size) {
        throw new Error('The solver returned an empty PDF.');
    }

    solutionPdfBlob = blob;
    solutionPdfFilename = filename || solutionPdfFilename;
    solutionPdfViewUrl = viewUrl || '';
    pdfViewerController.setPdf({
        blob,
        viewUrl: solutionPdfViewUrl,
        filename: solutionPdfFilename,
    });
    resultTitle.textContent = 'Solution ready';
    setHidden(viewPdfButton, true);
    setHidden(solutionOutputPanel, true);
    showSolverOutputs({
        latex: currentSolutionLatex,
        pdfState: 'ready',
        status: 'PDF ready. Choose how to view or download your solution.',
        filename: `${solutionPdfFilename}.tex`,
    });
    showStatusPanel();
    showResult();
}

function currentModeValue() {
    const checked = modeInputs.find((input) => input.checked);
    return checked ? checked.value : 'text';
}

function selectedTechniques() {
    if (!techniqueContainer) {
        return [];
    }
    return Array.from(
        techniqueContainer.querySelectorAll('input[name="techniques"]:checked'),
    ).map((input) => input.value);
}

function updateTechniqueState() {
    if (!techniqueContainer) {
        return;
    }
    const checkboxes = Array.from(
        techniqueContainer.querySelectorAll('input[name="techniques"]'),
    );
    const selected = checkboxes.filter((checkbox) => checkbox.checked).length;
    const atLimit = selected >= maxTechniques;

    checkboxes.forEach((checkbox) => {
        checkbox.disabled = !checkbox.checked && atLimit;
    });

    if (techniqueCount) {
        techniqueCount.textContent = `${selected} / ${maxTechniques} selected`;
    }

    if (techniqueHelp) {
        if (!branchSelect?.value) {
            techniqueHelp.textContent = 'Choose a branch first.';
        } else if (atLimit) {
            techniqueHelp.textContent = `You can select up to ${maxTechniques} techniques. Deselect one to choose another.`;
        } else {
            techniqueHelp.textContent = `Optional: select up to ${maxTechniques} techniques to guide the model.`;
        }
    }
}

function renderTechniques() {
    if (!techniqueContainer) {
        return;
    }
    techniqueContainer.innerHTML = '';
    const branch = branchSelect?.value || '';
    const techniques = branches[branch] || [];

    if (!techniques.length) {
        updateTechniqueState();
        return;
    }

    techniques.forEach((technique) => {
        const label = document.createElement('label');
        label.className = 'solver-technique';

        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.name = 'techniques';
        checkbox.value = technique;
        checkbox.addEventListener('change', updateTechniqueState);

        const text = document.createElement('span');
        text.textContent = technique;

        label.append(checkbox, text);
        techniqueContainer.appendChild(label);
    });

    updateTechniqueState();
}

function updateProblemCount() {
    if (!problemInput || !problemCount) {
        return;
    }
    const length = problemInput.value.length;
    problemCount.textContent = `${length} / ${maxProblemChars} characters`;
    problemCount.classList.toggle('is-warning', length > maxProblemChars * 0.9);
}

function setMode(mode) {
    currentMode = mode === 'image' ? 'image' : 'text';
    setHidden(textPanel, currentMode !== 'text');
    setHidden(imagePanel, currentMode !== 'image');
    if (problemInput) {
        problemInput.required = currentMode === 'text';
    }
    if (fileInput) {
        fileInput.required = currentMode === 'image';
    }
    if (readingStep) {
        readingStep.hidden = currentMode !== 'image';
    }
    hideErrorBanner();
}

function resetImagePreview() {
    if (imagePreviewUrl) {
        URL.revokeObjectURL(imagePreviewUrl);
        imagePreviewUrl = '';
    }
    if (imageThumb) {
        imageThumb.removeAttribute('src');
    }
    if (imageName) {
        imageName.textContent = '';
    }
    if (imageSize) {
        imageSize.textContent = '';
    }
    setHidden(imagePreview, true);
}

function formatBytes(bytes) {
    if (bytes >= 1024 * 1024) {
        return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    }
    if (bytes >= 1024) {
        return `${Math.round(bytes / 1024)} KB`;
    }
    return `${bytes} bytes`;
}

function updateImagePreview() {
    resetImagePreview();
    const file = fileInput?.files?.[0];
    if (!file) {
        return;
    }

    imagePreviewUrl = URL.createObjectURL(file);
    imageThumb.src = imagePreviewUrl;
    imageName.textContent = file.name;
    imageSize.textContent = `${formatBytes(file.size)} selected`;
    setHidden(imagePreview, false);
}

async function postFormData(formData, signal) {
    return streaming.postFormData(solverEndpoint, formData, signal, csrfToken);
}

function streamTextResponse(
    response,
    onChunk,
    onStatus = () => {},
    onProgress = () => {},
    onDone = () => {},
    onReplace = null,
    handlers = {},
) {
    return streaming.streamTextResponse(
        response,
        onChunk,
        onStatus,
        onProgress,
        (message) => {
            const invalidError = new Error(message);
            invalidError.code = 'INVALID_PROBLEM';
            throw invalidError;
        },
        onDone,
        onReplace,
        handlers,
    );
}

async function readProblemWithStream(file, signal) {
    const readFormData = new FormData();
    readFormData.append('action', 'read');
    readFormData.append('fileInput', file);

    imageOutput.textContent = '';
    setHidden(imageOutputPanel, false);
    return withRunNotice('Reading the image...', async () => {
        const response = await postFormData(readFormData, signal);
        const { text } = await streamTextResponse(
            response,
            (chunk) => {
                imageOutput.textContent += chunk;
                imageOutput.scrollTop = imageOutput.scrollHeight;
            },
            appendStatus,
            undefined,
            undefined,
            (replacement) => {
                imageOutput.textContent = replacement;
                imageOutput.scrollTop = imageOutput.scrollHeight;
            },
        );
        return text;
    });
}

async function solveProblemWithStream(problemText, signal) {
    const solveFormData = new FormData();
    solveFormData.append('action', 'solve');
    solveFormData.append('problem', problemText);
    solveFormData.append('branch', branchSelect?.value || '');
    selectedTechniques().forEach((technique) => {
        solveFormData.append('techniques', technique);
    });
    const notes = notesInput?.value.trim();
    if (notes) {
        solveFormData.append('additional_technique', notes);
    }
    solveFormData.append('source', currentMode);
    if (document.getElementById('solver-deep-reasoning')?.checked) {
        solveFormData.append('deep_reasoning', 'on');
    }
    solveFormData.append('started_at', workflowStartedAt);

    solutionOutput.textContent = '';
    resetReasoningAndTechniques();
    setHidden(solutionOutputPanel, false);
    let solvingStarted = false;
    const markSolving = () => {
        if (solvingStarted) {
            return;
        }
        solvingStarted = true;
        setLoadingState('solving');
        setStatusPill('Solving', 'solving');
        setSolverStep('solving');
        startGuidanceComposer();
    };
    return withRunNotice('Solving your problem...', async () => {
        const response = await postFormData(solveFormData, signal);

        const { text } = await streamTextResponse(response, (chunk, payload) => {
            captureRunId(payload);
            markSolving();
            solutionOutput.textContent += chunk;
            solutionOutput.scrollTop = solutionOutput.scrollHeight;
            loadingMessage.textContent = 'The math model is streaming the solution.';
        }, (statusText, payload) => {
            captureRunId(payload);
            appendStatus(statusText);
            if (
                statusText === 'Math problem verified.'
                || statusText.startsWith('Starting ')
            ) {
                markSolving();
            }
        }, (progressText, payload) => {
            captureRunId(payload);
            updateProgressStatus(progressText);
        }, (completion) => {
            captureRunId(completion);
            solverCompletion = completion;
            stopGuidanceComposer();
        }, (replacement, payload) => {
            captureRunId(payload);
            solutionOutput.textContent = replacement;
            solutionOutput.scrollTop = solutionOutput.scrollHeight;
        }, {
            onReasoning: (delta, payload) => {
                captureRunId(payload);
                markSolving();
                handleReasoningDelta(delta);
                loadingMessage.textContent = 'The math model is reasoning through the problem.';
            },
            onTechnique: (payload) => {
                captureRunId(payload);
                handleTechniqueEvent(payload);
            },
            onGuidance: (payload) => {
                captureRunId(payload);
                appendStatus(payload.text || 'Applying your guidance and continuing...');
                setGuidanceStatus('Guidance applied. Continuing from the current reasoning and draft...');
                loadingMessage.textContent = 'Applying your guidance and continuing...';
            },
            onContinuation: (payload) => {
                captureRunId(payload);
                setGuidanceStatus('Continuing from the model\'s previous reasoning and draft...');
            },
            onReasoningReplace: (text) => {
                resetReasoningOutput();
                if (text) {
                    handleReasoningDelta(text);
                }
                resetTechniqueTracker();
            },
        });
        return text;
    });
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
        throw new Error(data.error || 'Could not save this work.');
    }
    return data;
}

async function saveSolver(complete) {
    const content = complete ? currentSolutionLatex : (solutionOutput?.textContent || '');
    const reasoning = reasoningOutput?.textContent || '';
    const inputs = {
        problem: problemInput?.value || '',
        branch: branchSelect?.value || '',
        techniques: selectedTechniques(),
        additional_technique: notesInput?.value || '',
        source: currentMode,
    };
    const metadata = {
        started_at: workflowStartedAt,
        client_timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || '',
        deep_reasoning: Boolean(document.getElementById('solver-deep-reasoning')?.checked),
    };
    return postJson('/solver/save/', {
        entry_id: savedEntryId,
        run_id: activeRunId,
        content,
        reasoning,
        inputs,
        metadata,
        complete,
    });
}

async function saveSolverProgress() {
    if (!saveToolbar || saveToolbar.dataset.anonymous === 'true') {
        window.alert('Sign in or create an account to save this progress.');
        return null;
    }
    const data = await saveSolver(false);
    savedEntryId = data.entry_id;
    savedProgress = true;
    setHidden(saveToolbar, true);
    activeRequestScope?.abort();
    return data;
}

async function saveSolverHistory() {
    if (!saveToolbar || saveToolbar.dataset.anonymous === 'true') {
        window.alert('Sign in or create an account to save this solution.');
        return null;
    }
    const data = await saveSolver(true);
    savedEntryId = data.entry_id;
    setHidden(saveToolbar, true);
    return data;
}

async function loadResume(entryId) {
    const response = await fetch(`/history/${entryId}/resume-data/`);
    if (!response.ok) {
        throw new Error('Could not load this saved session.');
    }
    const data = await response.json();
    resumeEntryId = data.entry_id;
    savedEntryId = data.entry_id;
    const inputs = data.inputs || {};
    document.getElementById('solver-deep-reasoning').checked = Boolean((data.metadata || {}).deep_reasoning);
    problemInput.value = inputs.problem || '';
    currentProblem = inputs.problem || '';
    branchSelect.value = inputs.branch || '';
    renderTechniques();
    (inputs.techniques || []).forEach((technique) => {
        const checkbox = techniqueContainer?.querySelector(
            `input[name="techniques"][value="${CSS.escape(technique)}"]`,
        );
        if (checkbox) {
            checkbox.checked = true;
        }
    });
    updateTechniqueState();
    notesInput.value = inputs.additional_technique || '';
    setMode('text');
    solutionOutput.textContent = data.content || '';
    reasoningOutput.textContent = data.reasoning || '';
    setHidden(reasoningOutputPanel, !data.reasoning);
    setHidden(solutionOutputPanel, false);
    setHidden(formPanel, false);
    setHidden(resultPanel, true);
    setHidden(saveToolbar, false);
    solveSubmitButton.textContent = 'Continue saved solution';
    appendStatus('Loaded the saved session. Continue when ready.');
}

async function loadRestore(entryId) {
    const response = await fetch(`/history/${entryId}/resume-data/`);
    if (!response.ok) {
        throw new Error('Could not load this saved solution.');
    }
    const data = await response.json();
    resumeEntryId = '';
    const inputs = data.inputs || {};
    document.getElementById('solver-deep-reasoning').checked = Boolean((data.metadata || {}).deep_reasoning);
    problemInput.value = inputs.problem || '';
    currentProblem = inputs.problem || '';
    branchSelect.value = inputs.branch || '';
    renderTechniques();
    (inputs.techniques || []).forEach((technique) => {
        const checkbox = techniqueContainer?.querySelector(
            `input[name="techniques"][value="${CSS.escape(technique)}"]`,
        );
        if (checkbox) {
            checkbox.checked = true;
        }
    });
    updateTechniqueState();
    notesInput.value = inputs.additional_technique || '';
    setMode('text');
    solutionOutput.textContent = data.content || '';
    reasoningOutput.textContent = data.reasoning || '';
    setHidden(reasoningOutputPanel, !data.reasoning);
    setHidden(solutionOutputPanel, false);
    setHidden(formPanel, false);
    setHidden(resultPanel, true);
    setHidden(saveToolbar, false);
    solveSubmitButton.textContent = 'Solve problem';
    appendStatus('Restored the saved solution. You can edit it and solve again.');
}

async function resumeSolverWithStream(entryId, signal) {
    return withRunNotice('Continuing the saved solution...', async () => {
        const formData = new FormData();
        formData.append('entry_id', entryId);
        const response = await postFormData('/solver/resume/', formData, signal);
        await streamTextResponse(
            response,
            (chunk) => {
                solutionOutput.textContent += chunk;
                solutionOutput.scrollTop = solutionOutput.scrollHeight;
                loadingMessage.textContent = 'The model is continuing the saved solution.';
            },
            appendStatus,
            updateProgressStatus,
            (completion) => {
                solverCompletion = completion;
            },
            (replacement) => {
                solutionOutput.textContent = replacement;
                solutionOutput.scrollTop = solutionOutput.scrollHeight;
            },
            {
                onReasoning: (delta) => {
                    handleReasoningDelta(delta);
                    loadingMessage.textContent = 'The model is continuing its reasoning.';
                },
            },
        );
        return (solutionOutput.textContent || '').trim();
    });
}

function resetReasoningAndTechniques() {
    resetReasoningOutput();
    resetTechniqueTracker();
}

async function sendGuidance(event) {
    event?.preventDefault();
    if (guidanceInFlight) {
        return;
    }
    const comment = guidanceInput?.value.trim() || '';
    if (!comment) {
        setGuidanceStatus('Enter a guidance comment first.', true);
        guidanceInput?.focus();
        return;
    }
    if (!activeRunId) {
        setGuidanceStatus('Guidance is not available until the model starts solving.', true);
        return;
    }
    if (!guidanceUrl) {
        setGuidanceStatus('Guidance is not available right now.', true);
        return;
    }

    guidanceInFlight = true;
    refreshGuidanceSubmit();
    setGuidanceStatus('Sending guidance...');
    try {
        const payload = new FormData();
        payload.append('run_id', activeRunId);
        payload.append('comment', comment);
        const response = await fetch(guidanceUrl, {
            method: 'POST',
            body: payload,
            headers: csrfToken ? { 'X-CSRFToken': csrfToken } : {},
        });
        let data = {};
        try {
            data = await response.json();
        } catch {
            // Keep the generic message when the response is not JSON.
        }
        if (!response.ok) {
            throw new Error(data.error || 'Could not send guidance. Please try again.');
        }
        if (guidanceInput && guidanceInput.value.trim() === comment) {
            // Preserve edits made while the request was in flight.
            guidanceInput.value = '';
        }
        updateGuidanceCount();
        const pending = data.pending ? ` (${data.pending} queued)` : '';
        setGuidanceStatus(`Guidance queued${pending}. It will be applied after the current chunk.`);
        appendStatus('Guidance sent to the solver.');
    } catch (error) {
        setGuidanceStatus(error.message || 'Could not send guidance. Please try again.', true);
        guidanceInput?.focus();
    } finally {
        guidanceInFlight = false;
        refreshGuidanceSubmit();
    }
}

async function requestPdf(solution, signal, completion = null) {
    const pdfFormData = new FormData();
    pdfFormData.append('action', 'pdf');
    pdfFormData.append('solution', solution);
    pdfFormData.append('problem', currentProblem);
    pdfFormData.append('generation_complete', 'true');
    if (completion?.result_token) {
        pdfFormData.append('result_token', completion.result_token);
    }
    pdfFormData.append('branch', branchSelect?.value || '');
    selectedTechniques().forEach((technique) => {
        pdfFormData.append('techniques', technique);
    });
    pdfFormData.append('source', currentMode);
    pdfFormData.append('started_at', workflowStartedAt);
    pdfFormData.append(
        'client_timezone',
        Intl.DateTimeFormat().resolvedOptions().timeZone || '',
    );

    const response = await postFormData(pdfFormData, signal);
    const contentType = (response.headers.get('Content-Type') || '').toLowerCase();
    const contentDisposition = (response.headers.get('Content-Disposition') || '').toLowerCase();
    const isPdfResponse =
        contentType.includes('application/pdf')
        || contentDisposition.includes('.pdf');

    if (!isPdfResponse) {
        let message = 'Something went wrong while creating the PDF.';
        try {
            const data = await response.json();
            message = data.error || message;
            if (data.filename) {
                solutionPdfFilename = data.filename;
            }
        } catch (error) {
            // Keep the generic message when the response is not JSON.
        }
        throw new Error(message);
    }

    return {
        blob: await response.blob(),
        filename: streaming.filenameFromResponse(response) || solutionPdfFilename,
        viewUrl: response.headers.get('X-MathLLM-View-URL') || '',
    };
}

async function copySolutionLatex(target = resultCopy) {
    if (!currentSolutionLatex) {
        return;
    }
    try {
        await navigator.clipboard.writeText(currentSolutionLatex);
    } catch (error) {
        const helper = document.createElement('textarea');
        helper.value = currentSolutionLatex;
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

function downloadSolutionTex() {
    if (!currentSolutionLatex) {
        return;
    }
    const blob = new Blob([currentSolutionLatex], { type: 'application/x-tex' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = solutionPdfFilename.replace(/\.pdf$/i, '.tex');
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

function downloadSolutionPdf() {
    if (!solutionPdfBlob && !solutionPdfViewUrl) {
        return;
    }
    const useViewUrl = Boolean(solutionPdfViewUrl);
    const url = solutionPdfViewUrl || URL.createObjectURL(solutionPdfBlob);
    const link = document.createElement('a');
    link.href = url;
    link.download = solutionPdfFilename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    if (!useViewUrl) {
        window.setTimeout(() => URL.revokeObjectURL(url), 0);
    }
}

function validateForm() {
    if (currentMode === 'text') {
        const value = problemInput?.value.trim() || '';
        if (!value) {
            showErrorBanner('Enter a math problem.');
            problemInput?.focus();
            return false;
        }
        if (value.length < minProblemChars) {
            showErrorBanner(`Enter a complete math problem of at least ${minProblemChars} characters.`);
            problemInput?.focus();
            return false;
        }
        if (value.length > maxProblemChars) {
            showErrorBanner(`Keep the problem under ${maxProblemChars} characters.`);
            problemInput?.focus();
            return false;
        }
        if (/https?:\/\/|www\./i.test(value)) {
            showErrorBanner('Remove links from the problem text.');
            problemInput?.focus();
            return false;
        }
        if (/<[^>]+>/.test(value)) {
            showErrorBanner('Remove HTML from the problem text.');
            problemInput?.focus();
            return false;
        }
    } else {
        const file = fileInput?.files?.[0];
        if (!file) {
            showErrorBanner('Please upload an image before submitting.');
            fileInput?.focus();
            return false;
        }
        if (file.type && !file.type.startsWith('image/')) {
            showErrorBanner('Please upload an image file (PNG, JPEG, or another image format).');
            fileInput?.focus();
            return false;
        }
        if (file.size > maxImageBytes) {
            showErrorBanner('The image is too large. Please upload a file smaller than 15 MB.');
            fileInput?.focus();
            return false;
        }
    }

    if (!branchSelect?.value) {
        showErrorBanner('Choose the branch of mathematics.');
        branchSelect?.focus();
        return false;
    }

    const techniques = selectedTechniques();
    if (techniques.length > maxTechniques) {
        showErrorBanner(`Select at most ${maxTechniques} techniques.`);
        return false;
    }

    return true;
}

async function handleSubmit(event) {
    event.preventDefault();
    hideErrorBanner();

    if (!validateForm()) {
        setHidden(formPanel, false);
        return;
    }

    workflowStartedAt = new Date().toISOString();
    savedProgress = false;
    savedEntryId = '';

    setHidden(formPanel, true);
    setHidden(resultPanel, true);
    setHidden(loadingScreen, false);
    setHidden(saveToolbar, false);
    resetResultDisplay();
    setLoadingState(currentMode === 'image' ? 'reading' : 'validating');
    showStatusPanel();
    setStatusPill(currentMode === 'image' ? 'Reading' : 'Checking', currentMode === 'image' ? 'reading' : 'validating');
    setSolverStep(currentMode === 'image' ? 'reading' : 'validate');

    const requestScope = window.mathLlmRequests.begin();
    activeRequestScope = requestScope;
    if (cancelButton) {
        cancelButton.disabled = false;
    }
    try {
        let problem;
        if (currentMode === 'image') {
            const file = fileInput.files[0];
            problem = await readProblemWithStream(file, requestScope.signal);
            const trimmedProblem = (problem || '').trim();
            if (!trimmedProblem) {
                throw new Error('The image reader returned no problem text.');
            }
            problem = trimmedProblem;
            setLoadingState('validating');
            setStatusPill('Checking', 'validating');
            setSolverStep('validate');
        } else {
            problem = problemInput.value.trim();
        }
        currentProblem = problem;
        problemInput.value = problem;

        let solution;
        if (resumeEntryId) {
            solution = await resumeSolverWithStream(resumeEntryId, requestScope.signal);
        } else {
            solution = await solveProblemWithStream(problem, requestScope.signal);
        }

        if (!solution || !solution.trim()) {
            throw new Error('The model returned an empty solution.');
        }
        if (!solverCompletion || solverCompletion.complete !== true) {
            const incompleteError = new Error(
                'The model stopped before finishing the solution, so a PDF was not generated. '
                + 'You can download the partial LaTeX or try again.',
            );
            incompleteError.code = 'INCOMPLETE_GENERATION';
            throw incompleteError;
        }
        currentSolutionLatex = solution.trim();

        setLoadingState('generatingPdf');
        setStatusPill('PDF', 'pdf');
        setSolverStep('pdf');
        appendStatus('Formatting the final solution into a PDF document...');
        const pdfResult = await requestPdf(
            currentSolutionLatex,
            requestScope.signal,
            solverCompletion,
        );

        setStatusPill('Complete', 'complete');
        setSolverStep('complete');
        setHidden(saveToolbar, true);
        showPdfResult(pdfResult.blob, pdfResult.filename, pdfResult.viewUrl);
    } catch (error) {
        if (error.name === 'AbortError') {
            stopGuidanceComposer();
            if (savedProgress && savedEntryId) {
                setHidden(loadingScreen, true);
                hideStatusPanel();
                setSolverStep('');
                setStatusPill('Saved progress', 'complete');
                showErrorBanner('Progress saved. Open History to resume this solution.');
                setHidden(formPanel, false);
                status.announce('Progress saved. Open History to resume.');
                return;
            }
            setHidden(loadingScreen, true);
            hideStatusPanel();
            setSolverStep('');
            setStatusPill('Working');
            setHidden(formPanel, false);
            showErrorBanner('Solving cancelled.');
            status.announce('Solving cancelled.');
            return;
        }

        stopGuidanceComposer();
        const isInvalidProblem = error.code === 'INVALID_PROBLEM';
        const incompleteCodes = [
            'INCOMPLETE_GENERATION',
            'INCOMPLETE_STREAM',
            'incomplete_stream',
            'completion_marker_missing',
            'empty_output',
        ];
        const isIncomplete = incompleteCodes.includes(error.code);
        const errorMessage = isInvalidProblem
            ? error.message
            : error instanceof TypeError
                ? 'Could not reach the solver server. Check that the Django server is running and try again.'
                : error.message || 'Something went wrong.';

        setHidden(loadingScreen, true);
        hideStatusPanel();
        setStatusPill(isIncomplete ? 'Incomplete' : '', isIncomplete ? 'error' : '');
        setSolverStep('');
        showErrorBanner(errorMessage);

        if (isIncomplete) {
            const partial = (solutionOutput.textContent || '').trim();
            currentSolutionLatex = partial;
            setHidden(resultPanel, false);
            pdfViewerController.reset();
            setHidden(viewPdfButton, true);
            setHidden(solutionOutputPanel, true);
            showSolverOutputs({
                latex: partial,
                pdfState: 'unavailable',
                status: 'PDF is unavailable for this partial result. You can view or download the partial LaTeX.',
                filename: 'solution.tex',
            });
            appendStatus(
                'The response is incomplete. View or download the partial LaTeX or try again.',
            );
        } else {
            // Errors always restore the default form view. The loading screen
            // and progress panel belong to a running workflow.
            setHidden(resultPanel, true);
            setHidden(formPanel, false);
        }

        if (isInvalidProblem) {
            if (currentMode === 'text') {
                problemInput?.focus();
            } else {
                fileInput?.focus();
            }
        }
    } finally {
        requestScope.finish();
    }
}

modeInputs.forEach((input) => {
    input.addEventListener('change', () => {
saveProgressButton?.addEventListener('click', () => {
    saveSolverProgress().catch((error) => {
        showErrorBanner(error.message || 'Could not save progress.');
    });
});
saveHistoryButton?.addEventListener('click', () => {
    saveSolverHistory().catch((error) => {
        showErrorBanner(error.message || 'Could not save this solution.');
    });
});

const resumeId = new URLSearchParams(location.search).get('resume');
if (resumeId) {
    loadResume(resumeId).catch((error) => {
        showErrorBanner(error.message || 'Could not load this saved session.');
    });
} else {
    const restoreId = new URLSearchParams(location.search).get('restore');
    if (restoreId) {
        loadRestore(restoreId).catch((error) => {
            showErrorBanner(error.message || 'Could not load this saved session.');
        });
    }
}

setMode(currentModeValue());
    });
});

branchSelect?.addEventListener('change', renderTechniques);
problemInput?.addEventListener('input', updateProblemCount);
fileInput?.addEventListener('change', updateImagePreview);
resultCopy?.addEventListener('click', () => copySolutionLatex());
resultDownload?.addEventListener('click', downloadSolutionTex);
resultDownloadPdf?.addEventListener('click', downloadSolutionPdf);
outputViewLatex?.addEventListener('click', () => openLatexViewer(currentSolutionLatex, `${solutionPdfFilename}.tex`));
outputDownloadLatex?.addEventListener('click', downloadSolutionTex);
outputViewPdf?.addEventListener('click', () => pdfViewerController.open());
outputDownloadPdf?.addEventListener('click', downloadSolutionPdf);
latexCopy?.addEventListener('click', () => copySolutionLatex(latexCopy));
latexDownload?.addEventListener('click', downloadSolutionTex);
latexClose?.addEventListener('click', closeLatexViewer);
latexCloseFooter?.addEventListener('click', closeLatexViewer);
latexViewerDialog?.addEventListener('close', () => latexViewerDialog.classList.remove('is-fallback-open'));
guidanceForm?.addEventListener('submit', sendGuidance);
guidanceInput?.addEventListener('input', updateGuidanceCount);
guidanceForm?.addEventListener('keydown', (event) => {
    // Ctrl+Enter (or Cmd+Enter) submits without adding a newline to the note.
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        sendGuidance(event);
    }
});

cancelButton?.addEventListener('click', () => {
    cancelButton.disabled = true;
    stopGuidanceComposer();
    loadingTitle.textContent = 'Stopping...';
    loadingMessage.textContent = 'Cancelling the solver request.';
    setStatusPill('Stopping', 'cancelling');
    status.announce('Stopping the solver.');
    if (resumeEntryId) {
        resumeEntryId = '';
        savedEntryId = '';
    }
    window.mathLlmRequests.cancel();
});

if (form) {
    form.addEventListener('submit', handleSubmit);
}

if (saveToolbar?.dataset.anonymous === 'true') {
    saveProgressButton?.setAttribute('aria-disabled', 'true');
    saveHistoryButton?.setAttribute('aria-disabled', 'true');
}

setMode(currentModeValue());
updateProblemCount();
renderTechniques();
updateGuidanceCount();
