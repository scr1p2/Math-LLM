// Shared SSE streaming, status-log, and workflow-step helpers.
(() => {
    async function postFormData(endpoint, formData, signal, csrfToken = '') {
        return fetch(endpoint, {
            method: 'POST',
            body: formData,
            headers: csrfToken ? { 'X-CSRFToken': csrfToken } : {},
            signal,
        });
    }

    function formatProgress(payload) {
        if (!payload) {
            return '';
        }
        const parts = [];
        if (payload.text) {
            parts.push(payload.text);
        } else if (payload.stage) {
            parts.push(
                payload.stage.charAt(0).toUpperCase() + payload.stage.slice(1),
            );
        }
        if (payload.elapsed_seconds !== undefined && payload.elapsed_seconds !== null) {
            parts.push(`${Number(payload.elapsed_seconds).toFixed(1)}s`);
        }
        if (payload.completed !== undefined && payload.completed !== null && payload.total) {
            parts.push(`${payload.completed}/${payload.total} problems`);
        }
        if (payload.reasoning_chars) {
            parts.push(`${payload.reasoning_chars} reasoning chars`);
        }
        if (payload.chars) {
            parts.push(`${payload.chars} answer chars`);
        }
        if (payload.tokens) {
            const mark = payload.tokens_estimated ? '~' : '';
            parts.push(`${mark}${payload.tokens} tokens`);
        }
        if (Number(payload.limit) > 0) {
            parts.push(`limit ${payload.limit}`);
        }
        if (payload.attempt && payload.attempt > 1) {
            parts.push(`attempt ${payload.attempt}`);
        }
        return parts.join(' · ');
    }

    function streamError(message, code = 'STREAM_ERROR') {
        const error = new Error(message);
        error.code = code;
        return error;
    }

    async function streamTextResponse(
        response,
        onChunk,
        onStatus = () => {},
        onProgress = () => {},
        onInvalid = null,
        onDone = null,
        onReplace = null,
        handlers = {},
    ) {
        if (!response.ok || !response.body) {
            const errorText = await response.text();
            let message = errorText;
            let code = 'REQUEST_FAILED';
            try {
                const data = JSON.parse(errorText);
                if (data && data.error) {
                    message = data.error;
                }
                if (data && data.code) {
                    code = data.code;
                }
            } catch {
                // Keep the raw text when the response is not JSON.
            }
            throw streamError(message || 'The live model response failed.', code);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let text = '';
        let reasoning = '';
        let sawDone = false;
        let completion = null;

        function handlePayload(payload) {
            if (payload?.run_id && window.mathLlmRequests?.setRunId) {
                window.mathLlmRequests.setRunId(payload.run_id);
            }
            if (payload.type === 'error') {
                throw streamError(
                    payload.error || payload.text || 'The model reported an error.',
                    payload.code || 'MODEL_ERROR',
                );
            }
            if (payload.type === 'invalid') {
                const message = payload.error || payload.text || 'The input was rejected.';
                if (typeof onInvalid === 'function') {
                    onInvalid(message, payload);
                    return;
                }
                throw streamError(message, 'INVALID_PROBLEM');
            }
            if (payload.type === 'content') {
                text += payload.text || '';
                onChunk(payload.text || '', payload);
            } else if (payload.type === 'reasoning') {
                reasoning += payload.text || '';
                if (typeof handlers.onReasoning === 'function') {
                    handlers.onReasoning(payload.text || '', payload);
                }
            } else if (payload.type === 'technique') {
                if (typeof handlers.onTechnique === 'function') {
                    handlers.onTechnique(payload);
                }
            } else if (payload.type === 'batch_complete') {
                if (typeof handlers.onBatchComplete === 'function') {
                    handlers.onBatchComplete(payload);
                }
            } else if (payload.type === 'guidance') {
                if (typeof handlers.onGuidance === 'function') {
                    handlers.onGuidance(payload);
                }
            } else if (payload.type === 'continuation') {
                if (typeof handlers.onContinuation === 'function') {
                    handlers.onContinuation(payload);
                }
            } else if (payload.type === 'replace') {
                if ((payload.channel || 'content') === 'reasoning') {
                    reasoning = payload.text || '';
                    if (typeof handlers.onReasoningReplace === 'function') {
                        handlers.onReasoningReplace(reasoning, payload);
                    }
                } else {
                    text = payload.text || '';
                    if (typeof onReplace === 'function') {
                        onReplace(text, payload);
                    } else {
                        onChunk('');
                    }
                }
            } else if (payload.type === 'reset') {
                if ((payload.channel || 'content') === 'reasoning') {
                    reasoning = '';
                    if (typeof handlers.onReasoningReplace === 'function') {
                        handlers.onReasoningReplace('', payload);
                    }
                } else {
                    text = '';
                    if (typeof onReplace === 'function') {
                        onReplace('', payload);
                    }
                }
            } else if (payload.type === 'status') {
                onStatus(payload.text || payload.message || '', payload);
            } else if (payload.type === 'warning') {
                onStatus(payload.text || payload.message || payload.error || '', payload);
            } else if (payload.type === 'progress') {
                onProgress(formatProgress(payload), payload);
            } else if (payload.type === 'done') {
                sawDone = true;
                completion = payload;
                if (payload.complete !== true && payload.error) {
                    onStatus(payload.error, payload);
                }
                if (typeof onDone === 'function') {
                    onDone(payload);
                }
            }
        }

        try {
            while (true) {
                const { value, done } = await reader.read();
                if (done) {
                    break;
                }

                buffer += decoder.decode(value, { stream: true });
                const events = buffer.split('\n\n');
                buffer = events.pop() || '';

                for (const eventText of events) {
                    const line = eventText.trim();
                    if (!line.startsWith('data:')) {
                        continue;
                    }
                    handlePayload(JSON.parse(line.replace(/^data:\s*/, '')));
                }
            }

            if (buffer.trim().startsWith('data:')) {
                handlePayload(JSON.parse(buffer.trim().replace(/^data:\s*/, '')));
            }
        } catch (error) {
            try {
                await reader.cancel();
            } catch {
                // The stream may already be closed.
            }
            throw error;
        }

        if (!sawDone) {
            throw streamError(
                'The model stream ended before the response was complete.',
                'INCOMPLETE_STREAM',
            );
        }

        return { text, reasoning, completion };
    }

    function createStatusEntry(container, label, className = '') {
        const entry = document.createElement('div');
        entry.className = `status-entry ${className}`.trim();
        const timestamp = document.createElement('time');
        const now = new Date();
        timestamp.className = 'status-time';
        timestamp.dateTime = now.toISOString();
        timestamp.textContent = now.toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
        });
        entry.append(timestamp, document.createTextNode(` ${label}`));
        container.appendChild(entry);
        container.scrollTop = container.scrollHeight;
        return entry;
    }

    function appendStatus(container, text) {
        if (!text || !text.trim()) {
            return;
        }
        createStatusEntry(container, text.trim());
    }

    function setStatusPill(element, label, state = '') {
        if (!element) {
            return;
        }
        element.textContent = label;
        element.dataset.state = state;
    }

    function setHidden(element, isHidden) {
        if (element) {
            element.classList.toggle('hidden', isHidden);
        }
    }

    function stepName(step) {
        return step.dataset.workflowStep || step.dataset.solverStep || '';
    }

    function createStatusController({
        log = null,
        pill = null,
        steps = [],
        message = null,
        announcer = null,
        progressClassName = 'status-progress',
    } = {}) {
        let progressEntry = null;
        let currentStep = '';

        function announce(text) {
            if (announcer && text) {
                announcer.textContent = text;
            }
        }

        function clearLog() {
            if (!log) {
                return;
            }
            log.innerHTML = '';
            progressEntry = null;
        }

        function append(text) {
            if (log) {
                appendStatus(log, text);
            }
        }

        function updateProgress(text) {
            if (!text) {
                return;
            }
            if (log && !progressEntry) {
                progressEntry = createStatusEntry(log, text, progressClassName);
            } else if (progressEntry) {
                progressEntry.lastChild.textContent = ` ${text}`;
            }
            if (message) {
                message.textContent = text;
            }
            if (log) {
                log.scrollTop = log.scrollHeight;
            }
        }

        function setPill(label, state = '') {
            setStatusPill(pill, label, state);
            announce(label);
        }

        function setMessage(text) {
            if (message) {
                message.textContent = text;
            }
        }

        function setStep(activeStep) {
            currentStep = setWorkflowStep(steps, activeStep, currentStep);
        }

        return {
            announce,
            append,
            clearLog,
            setMessage,
            setPill,
            setStep,
            updateProgress,
        };
    }

    function setWorkflowStep(steps, activeStep, currentStep) {
        let nextCurrent = currentStep;
        if (activeStep === '') {
            nextCurrent = '';
        } else if (steps.some((step) => stepName(step) === activeStep)) {
            nextCurrent = activeStep;
        }

        const current = ['error', 'complete'].includes(activeStep)
            ? nextCurrent
            : activeStep;
        const activeIndex = steps.findIndex((step) => stepName(step) === current);
        steps.forEach((step, index) => {
            const isComplete = activeStep === 'complete' || index < activeIndex;
            const isActive = activeStep !== 'error'
                && activeStep !== 'complete'
                && index === activeIndex;
            const isError = activeStep === 'error' && index === activeIndex;
            step.classList.toggle('is-complete', isComplete);
            step.classList.toggle('is-active', isActive);
            step.classList.toggle('is-error', isError);
            if (isActive || isError) {
                step.setAttribute('aria-current', 'step');
            } else {
                step.removeAttribute('aria-current');
            }
        });
        return nextCurrent;
    }

    function filenameFromResponse(response) {
        const explicit = response.headers.get('X-MathLLM-Filename');
        if (explicit) {
            return explicit;
        }

        const disposition = response.headers.get('Content-Disposition') || '';
        const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
        if (encoded) {
            try {
                return decodeURIComponent(encoded[1]);
            } catch (error) {
                // Fall through to the plain filename when decoding fails.
            }
        }

        const plain = /filename="?([^";]+)"?/i.exec(disposition);
        return plain ? plain[1] : '';
    }

    window.mathLlmStreaming = {
        postFormData,
        streamTextResponse,
        formatProgress,
        createStatusEntry,
        appendStatus,
        setHidden,
        setStatusPill,
        setWorkflowStep,
        createStatusController,
        filenameFromResponse,
    };
})();
