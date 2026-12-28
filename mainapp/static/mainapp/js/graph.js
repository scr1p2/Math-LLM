(() => {
    const canvas = document.getElementById('graph-canvas');
    const ctx = canvas.getContext('2d');
    const textarea = document.getElementById('graph-expressions');
    const paramName = document.getElementById('graph-param-name');
    const paramMin = document.getElementById('graph-param-min');
    const paramMax = document.getElementById('graph-param-max');
    const paramValue = document.getElementById('graph-param-value');
    const xminInput = document.getElementById('graph-xmin');
    const xmaxInput = document.getElementById('graph-xmax');
    const yminInput = document.getElementById('graph-ymin');
    const ymaxInput = document.getElementById('graph-ymax');
    const plotButton = document.getElementById('graph-plot');
    const resetButton = document.getElementById('graph-reset');
    const playButton = document.getElementById('graph-play');
    const saveButton = document.getElementById('graph-save');
    const saveToolbar = document.getElementById('graph-save-toolbar');
    const status = document.getElementById('graph-status');
    const errorBox = document.getElementById('graph-error');
    const legend = document.getElementById('graph-legend');
    const traceBox = document.getElementById('graph-trace');
    const tableHead = document.querySelector('#graph-table thead');
    const tableBody = document.querySelector('#graph-table tbody');
    const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

    const FUNCTIONS = {
        sin: Math.sin,
        cos: Math.cos,
        tan: Math.tan,
        asin: Math.asin,
        acos: Math.acos,
        atan: Math.atan,
        sqrt: Math.sqrt,
        log: Math.log,
        ln: Math.log,
        log10: Math.log10,
        exp: Math.exp,
        abs: Math.abs,
        floor: Math.floor,
        ceil: Math.ceil,
        min: Math.min,
        max: Math.max,
    };
    const CONSTANTS = { pi: Math.PI, e: Math.E };
    const COLORS = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2'];

    const state = {
        spec: null,
        view: { xmin: -10, xmax: 10, ymin: -5, ymax: 5 },
        parsedExpressions: [],
        animation: { playing: false, direction: 1, frame: null, frameCount: 0 },
        pointer: null,
        drag: null,
        historyId: null,
    };

    function setHidden(element, isHidden) {
        if (element) {
            element.classList.toggle('hidden', isHidden);
        }
    }

    function setError(message) {
        if (!message) {
            errorBox.hidden = true;
            errorBox.textContent = '';
            return;
        }
        errorBox.hidden = false;
        errorBox.textContent = message;
    }

    function setStatus(message) {
        status.textContent = message;
    }

    function tokenize(input) {
        const tokens = [];
        const pattern = /\s*(\d+(?:\.\d*)?|\.\d+|[A-Za-z_]\w*|[\+\-\*\/\^\%\(\),])/y;
        let position = 0;
        while (position < input.length) {
            pattern.lastIndex = position;
            const match = pattern.exec(input);
            if (!match) {
                throw new Error(`Unexpected character "${input[position]}" in expression.`);
            }
            const token = match[1];
            if (/^\d/.test(token) || /^\d*\.\d/.test(token)) {
                tokens.push({ type: 'number', value: Number(token) });
            } else if (/^[A-Za-z_]/.test(token)) {
                tokens.push({ type: 'name', value: token });
            } else {
                tokens.push({ type: 'operator', value: token });
            }
            position = pattern.lastIndex;
        }
        return tokens;
    }

    function parseExpression(input) {
        const tokens = tokenize(input);
        let position = 0;

        function peek() {
            return tokens[position];
        }

        function consume(value) {
            const token = peek();
            if (!token || token.value !== value) {
                throw new Error(`Expected "${value}" in expression.`);
            }
            position += 1;
        }

        function parsePrimary() {
            const token = peek();
            if (!token) {
                throw new Error('Unexpected end of expression.');
            }
            if (token.type === 'number') {
                position += 1;
                return { type: 'number', value: token.value };
            }
            if (token.type === 'name') {
                position += 1;
                if (peek()?.value === '(') {
                    consume('(');
                    const args = [];
                    if (peek()?.value !== ')') {
                        args.push(parseAdditive());
                        while (peek()?.value === ',') {
                            consume(',');
                            args.push(parseAdditive());
                        }
                    }
                    consume(')');
                    return { type: 'call', name: token.value, args };
                }
                return { type: 'name', value: token.value };
            }
            if (token.value === '(') {
                consume('(');
                const expression = parseAdditive();
                consume(')');
                return expression;
            }
            throw new Error(`Unexpected token "${token.value}".`);
        }

        function parseUnary() {
            const token = peek();
            if (token?.value === '-') {
                position += 1;
                return { type: 'unary', operator: '-', operand: parseUnary() };
            }
            if (token?.value === '+') {
                position += 1;
                return parseUnary();
            }
            return parsePower();
        }

        function parsePower() {
            const base = parsePrimary();
            if (peek()?.value === '^') {
                consume('^');
                return { type: 'binop', operator: '^', left: base, right: parseUnary() };
            }
            return base;
        }

        function parseMultiplicative() {
            let left = parsePower();
            while (peek()?.value === '*' || peek()?.value === '/' || peek()?.value === '%') {
                const operator = peek().value;
                position += 1;
                left = { type: 'binop', operator, left, right: parsePower() };
            }
            return left;
        }

        function parseAdditive() {
            let left = parseMultiplicative();
            while (peek()?.value === '+' || peek()?.value === '-') {
                const operator = peek().value;
                position += 1;
                left = { type: 'binop', operator, left, right: parseMultiplicative() };
            }
            return left;
        }

        const ast = parseAdditive();
        if (position !== tokens.length) {
            throw new Error('Unexpected token at the end of the expression.');
        }
        return ast;
    }

    function collectNames(node) {
        if (!node) {
            return new Set();
        }
        if (node.type === 'name') {
            return new Set([node.value]);
        }
        if (node.type === 'call') {
            return node.args.reduce((set, arg) => new Set([...set, ...collectNames(arg)]), new Set());
        }
        if (node.type === 'binop') {
            return new Set([...collectNames(node.left), ...collectNames(node.right)]);
        }
        if (node.type === 'unary') {
            return collectNames(node.operand);
        }
        return new Set();
    }

    function evaluateAst(node, variables) {
        if (!node) {
            return Number.NaN;
        }
        if (node.type === 'number') {
            return node.value;
        }
        if (node.type === 'name') {
            if (Object.hasOwn(variables, node.value)) {
                return variables[node.value];
            }
            if (Object.hasOwn(CONSTANTS, node.value)) {
                return CONSTANTS[node.value];
            }
            return Number.NaN;
        }
        if (node.type === 'unary') {
            const value = evaluateAst(node.operand, variables);
            return node.operator === '-' ? -value : value;
        }
        if (node.type === 'binop') {
            const left = evaluateAst(node.left, variables);
            const right = evaluateAst(node.right, variables);
            if (node.operator === '+') return left + right;
            if (node.operator === '-') return left - right;
            if (node.operator === '*') return left * right;
            if (node.operator === '/') return left / right;
            if (node.operator === '%') return left % right;
            if (node.operator === '^') return left ** right;
            return Number.NaN;
        }
        if (node.type === 'call') {
            const fn = FUNCTIONS[node.name];
            if (!fn) {
                return Number.NaN;
            }
            const args = node.args.map((arg) => evaluateAst(arg, variables));
            try {
                return Number(fn(...args));
            } catch {
                return Number.NaN;
            }
        }
        return Number.NaN;
    }

    function parseExpressions(text, parameterName) {
        const lines = text
            .split('\n')
            .map((line) => line.trim())
            .filter(Boolean);
        if (!lines.length) {
            throw new Error('Enter at least one equation.');
        }
        if (lines.length > 20) {
            throw new Error('Use at most 20 equations.');
        }
        const allowed = new Set(['x', 'pi', 'e', parameterName].filter(Boolean));
        return lines.map((line, index) => {
            const equals = line.indexOf('=');
            const expression = (equals >= 0 ? line.slice(equals + 1) : line).trim();
            if (!expression) {
                throw new Error(`Line ${index + 1} has no right-hand side.`);
            }
            const ast = parseExpression(expression);
            const names = collectNames(ast);
            const unknown = [...names].filter((name) => !allowed.has(name));
            if (unknown.length) {
                throw new Error(`Line ${index + 1} uses unknown variables: ${unknown.join(', ')}.`);
            }
            return {
                latex: line,
                expression,
                color: COLORS[index % COLORS.length],
                lineWidth: index === 0 ? 2.6 : 1.9,
            };
        });
    }

    function readNumber(input, fallback, name) {
        const value = Number(input.value);
        if (!Number.isFinite(value)) {
            throw new Error(`${name} must be a number.`);
        }
        return value;
    }

    function collectSpec() {
        const name = (paramName.value || 'a').trim() || 'a';
        if (!/^[A-Za-z_]\w*$/.test(name)) {
            throw new Error('Parameter name must be a valid identifier.');
        }
        const parameter = {
            name,
            min: readNumber(paramMin, -5, 'Parameter min'),
            max: readNumber(paramMax, 5, 'Parameter max'),
            value: readNumber(paramValue, 0, 'Parameter value'),
        };
        if (parameter.max < parameter.min) {
            throw new Error('Parameter max must be at least min.');
        }
        if (parameter.value < parameter.min || parameter.value > parameter.max) {
            throw new Error('Parameter value must be within its range.');
        }
        const expressions = parseExpressions(textarea.value, name);
        const xMin = readNumber(xminInput, -10, 'x min');
        const xMax = readNumber(xmaxInput, 10, 'x max');
        const yMin = readNumber(yminInput, -5, 'y min');
        const yMax = readNumber(ymaxInput, 5, 'y max');
        if (xMax <= xMin) {
            throw new Error('x max must be greater than x min.');
        }
        if (yMax <= yMin) {
            throw new Error('y max must be greater than y min.');
        }
        return {
            version: 1,
            expressions,
            xMin,
            xMax,
            yMin,
            yMax,
            parameter,
            showGrid: true,
            showAxes: true,
        };
    }

    function niceStep(range, target = 8) {
        if (!Number.isFinite(range) || range <= 0) {
            return 1;
        }
        const raw = range / target;
        const magnitude = 10 ** Math.floor(Math.log10(raw));
        const normalized = raw / magnitude;
        const factor = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10;
        return factor * magnitude;
    }

    function resizeCanvas() {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const width = canvas.clientWidth || 800;
        const height = canvas.clientHeight || 560;
        const targetWidth = Math.round(width * dpr);
        const targetHeight = Math.round(height * dpr);
        if (canvas.width !== targetWidth || canvas.height !== targetHeight) {
            canvas.width = targetWidth;
            canvas.height = targetHeight;
        }
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function draw({ legend: updateLegend = true, table: updateTable = true } = {}) {
        if (!state.spec) {
            return;
        }
        resizeCanvas();
        const width = canvas.clientWidth;
        const height = canvas.clientHeight;
        ctx.clearRect(0, 0, width, height);

        const { xmin, xmax, ymin, ymax } = state.view;
        const px = (x) => ((x - xmin) / (xmax - xmin)) * width;
        const py = (y) => height - ((y - ymin) / (ymax - ymin)) * height;
        const parameter = state.spec.parameter;

        ctx.lineWidth = 1;
        ctx.strokeStyle = 'rgba(127, 127, 127, 0.16)';
        const stepX = niceStep(xmax - xmin);
        const stepY = niceStep(ymax - ymin);
        ctx.beginPath();
        for (let x = Math.ceil(xmin / stepX) * stepX; x <= xmax; x += stepX) {
            const mx = Math.round(px(x)) + 0.5;
            ctx.moveTo(mx, 0);
            ctx.lineTo(mx, height);
        }
        for (let y = Math.ceil(ymin / stepY) * stepY; y <= ymax; y += stepY) {
            const my = Math.round(py(y)) + 0.5;
            ctx.moveTo(0, my);
            ctx.lineTo(width, my);
        }
        ctx.stroke();

        if (state.spec.showAxes) {
            ctx.strokeStyle = 'rgba(127, 127, 127, 0.65)';
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            if (ymin <= 0 && ymax >= 0) {
                const y = py(0);
                ctx.moveTo(0, y);
                ctx.lineTo(width, y);
            }
            if (xmin <= 0 && xmax >= 0) {
                const x = px(0);
                ctx.moveTo(x, 0);
                ctx.lineTo(x, height);
            }
            ctx.stroke();
        }

        ctx.font = '12px system-ui, sans-serif';
        ctx.fillStyle = 'rgba(127, 127, 127, 0.9)';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        for (let x = Math.ceil(xmin / stepX) * stepX; x <= xmax; x += stepX) {
            if (Math.abs(x) < stepX / 2) {
                continue;
            }
            ctx.fillText(formatTick(x), px(x), height - 18);
        }
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        for (let y = Math.ceil(ymin / stepY) * stepY; y <= ymax; y += stepY) {
            if (Math.abs(y) < stepY / 2) {
                continue;
            }
            ctx.fillText(formatTick(y), width - 8, py(y));
        }

        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 0, width, height);
        ctx.clip();
        for (const [index, expression] of state.spec.expressions.entries()) {
            ctx.strokeStyle = expression.color;
            ctx.lineWidth = expression.lineWidth;
            ctx.beginPath();
            let started = false;
            const ast = state.parsedExpressions[index];
            const steps = 600;
            for (let step = 0; step <= steps; step += 1) {
                const x = xmin + ((xmax - xmin) * step) / steps;
                const y = evaluateAst(ast, { x, [parameter.name]: parameter.value });
                if (!Number.isFinite(y)) {
                    started = false;
                    continue;
                }
                const pxValue = px(x);
                const pyValue = py(y);
                if (!Number.isFinite(pxValue) || !Number.isFinite(pyValue)) {
                    started = false;
                    continue;
                }
                if (!started) {
                    ctx.moveTo(pxValue, pyValue);
                    started = true;
                } else {
                    ctx.lineTo(pxValue, pyValue);
                }
            }
            ctx.stroke();
        }
        ctx.restore();

        if (state.pointer) {
            const x = state.pointer.x;
            const variables = { x, [parameter.name]: parameter.value };
            ctx.fillStyle = '#f59e0b';
            for (const [index, expression] of state.spec.expressions.entries()) {
                const y = evaluateAst(state.parsedExpressions[index], variables);
                if (!Number.isFinite(y)) {
                    continue;
                }
                ctx.beginPath();
                ctx.arc(px(x), py(y), 5, 0, Math.PI * 2);
                ctx.fill();
            }
        }

        ctx.fillStyle = 'rgba(127, 127, 127, 0.9)';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'top';
        ctx.fillText(
            `${parameter.name} = ${parameter.value.toFixed(2)} · x [${xmin}, ${xmax}] · y [${ymin}, ${ymax}]`,
            12,
            12,
        );

        renderTrace();
        if (updateLegend) {
            renderLegend();
        }
        if (updateTable) {
            renderTable();
        }
    }

    function formatValue(value, digits = 4) {
        const rounded = Number(value.toFixed(digits));
        return Number.isInteger(rounded)
            ? String(rounded)
            : rounded.toFixed(digits).replace(/0+$/, '').replace(/\.$/, '');
    }

    function formatTick(value) {
        const rounded = Number(value.toPrecision(10));
        return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(2).replace(/0+$/, '').replace(/\.$/, '');
    }

    function renderLegend() {
        legend.innerHTML = '';
        for (const expression of state.spec.expressions) {
            const item = document.createElement('span');
            const swatch = document.createElement('i');
            swatch.style.background = expression.color;
            item.append(swatch, document.createTextNode(expression.latex));
            legend.append(item);
        }
    }

    function renderTrace() {
        if (!traceBox) {
            return;
        }
        traceBox.replaceChildren();
        if (!state.pointer || !state.spec) {
            traceBox.hidden = true;
            return;
        }
        const parameter = state.spec.parameter;
        const variables = { x: state.pointer.x, [parameter.name]: parameter.value };
        const xItem = document.createElement('span');
        xItem.className = 'graph-trace-x';
        xItem.textContent = `x = ${formatValue(state.pointer.x, 4)}`;
        traceBox.append(xItem);
        for (const [index, expression] of state.spec.expressions.entries()) {
            const y = evaluateAst(state.parsedExpressions[index], variables);
            if (!Number.isFinite(y)) {
                continue;
            }
            const item = document.createElement('span');
            item.className = 'graph-trace-item';
            const swatch = document.createElement('i');
            swatch.style.background = expression.color;
            item.append(
                swatch,
                document.createTextNode(`${expression.latex}: y = ${formatValue(y, 4)}`),
            );
            traceBox.append(item);
        }
        traceBox.hidden = false;
    }

    function renderTable() {
        if (!tableBody) {
            return;
        }
        const { xmin, xmax } = state.view;
        const parameter = state.spec.parameter;
        if (tableHead) {
            const headerRow = document.createElement('tr');
            const xHeader = document.createElement('th');
            xHeader.scope = 'col';
            xHeader.textContent = 'x';
            headerRow.append(xHeader);
            for (const expression of state.spec.expressions) {
                const headerCell = document.createElement('th');
                headerCell.scope = 'col';
                const swatch = document.createElement('i');
                swatch.className = 'graph-table-swatch';
                swatch.style.background = expression.color;
                headerCell.append(swatch, document.createTextNode(expression.latex));
                headerRow.append(headerCell);
            }
            tableHead.replaceChildren(headerRow);
        }
        const rows = 9;
        tableBody.replaceChildren();
        for (let index = 0; index < rows; index += 1) {
            const x = xmin + ((xmax - xmin) * index) / (rows - 1);
            const row = document.createElement('tr');
            const xCell = document.createElement('td');
            xCell.textContent = formatValue(x, 4);
            row.append(xCell);
            for (const [expressionIndex, expression] of state.spec.expressions.entries()) {
                const y = evaluateAst(
                    state.parsedExpressions[expressionIndex],
                    { x, [parameter.name]: parameter.value },
                );
                const yCell = document.createElement('td');
                yCell.textContent = Number.isFinite(y) ? formatValue(y, 4) : '—';
                row.append(yCell);
            }
            tableBody.append(row);
        }
    }

    function readSpecFromInputs() {
        try {
            const spec = collectSpec();
            state.spec = spec;
            state.parsedExpressions = spec.expressions.map((expression) => parseExpression(expression.expression));
            state.view = {
                xmin: spec.xMin,
                xmax: spec.xMax,
                ymin: spec.yMin,
                ymax: spec.yMax,
            };
            setError(null);
            setStatus('Graph updated.');
            stopAnimation();
            return true;
        } catch (error) {
            setError(error.message);
            setStatus('Fix the highlighted issue and plot again.');
            return false;
        }
    }

    function plot() {
        if (readSpecFromInputs()) {
            setHidden(saveToolbar, false);
            draw();
        }
    }

    function resetView() {
        if (!state.spec) {
            return;
        }
        state.view = {
            xmin: state.spec.xMin,
            xmax: state.spec.xMax,
            ymin: state.spec.yMin,
            ymax: state.spec.yMax,
        };
        xminInput.value = state.view.xmin;
        xmaxInput.value = state.view.xmax;
        yminInput.value = state.view.ymin;
        ymaxInput.value = state.view.ymax;
        draw();
        setStatus('View reset.');
    }

    function updateParameterValue(value) {
        const parameter = state.spec.parameter;
        if (!parameter) {
            return;
        }
        const numeric = Number(value);
        if (!Number.isFinite(numeric)) {
            return;
        }
        parameter.value = Math.min(parameter.max, Math.max(parameter.min, numeric));
        paramValue.value = parameter.value;
    }

    function stopAnimation() {
        state.animation.playing = false;
        playButton.textContent = 'Animate';
        if (state.animation.frame) {
            cancelAnimationFrame(state.animation.frame);
            state.animation.frame = null;
        }
    }

    function animateFrame() {
        if (!state.animation.playing || !state.spec) {
            return;
        }
        const parameter = state.spec.parameter;
        const speed = (parameter.max - parameter.min) / 140;
        parameter.value += state.animation.direction * speed;
        if (parameter.value >= parameter.max) {
            parameter.value = parameter.max;
            state.animation.direction = -1;
        } else if (parameter.value <= parameter.min) {
            parameter.value = parameter.min;
            state.animation.direction = 1;
        }
        paramValue.value = parameter.value;
        state.animation.frameCount += 1;
        draw({
            legend: false,
            table: state.animation.frameCount % 6 === 0,
        });
        state.animation.frame = requestAnimationFrame(animateFrame);
    }

    function toggleAnimation() {
        if (!state.spec) {
            return;
        }
        state.animation.playing = !state.animation.playing;
        playButton.textContent = state.animation.playing ? 'Pause' : 'Animate';
        if (state.animation.playing) {
            animateFrame();
        } else if (state.animation.frame) {
            cancelAnimationFrame(state.animation.frame);
            state.animation.frame = null;
            draw();
        }
    }

    function eventPoint(event) {
        const rect = canvas.getBoundingClientRect();
        return {
            x: ((event.clientX - rect.left) / rect.width) * state.view.xmax
                + (1 - (event.clientX - rect.left) / rect.width) * state.view.xmin,
            y: state.view.ymax
                - ((event.clientY - rect.top) / rect.height) * (state.view.ymax - state.view.ymin),
        };
    }

    canvas.addEventListener('wheel', (event) => {
        if (!state.spec) {
            return;
        }
        event.preventDefault();
        const point = eventPoint(event);
        const factor = event.deltaY < 0 ? 0.85 : 1.18;
        const spanX = state.view.xmax - state.view.xmin;
        const spanY = state.view.ymax - state.view.ymin;
        const ratioX = (state.view.xmax - point.x) / spanX;
        const ratioY = (state.view.ymax - point.y) / spanY;
        state.view.xmin = point.x - spanX * factor * ratioX;
        state.view.xmax = point.x + spanX * factor * (1 - ratioX);
        state.view.ymin = point.y - spanY * factor * ratioY;
        state.view.ymax = point.y + spanY * factor * (1 - ratioY);
        xminInput.value = state.view.xmin;
        xmaxInput.value = state.view.xmax;
        yminInput.value = state.view.ymin;
        ymaxInput.value = state.view.ymax;
        draw();
    }, { passive: false });

    canvas.addEventListener('pointerdown', (event) => {
        if (!state.spec) {
            return;
        }
        state.drag = { startX: event.clientX, startY: event.clientY, ...state.view };
        canvas.setPointerCapture(event.pointerId);
    });

    canvas.addEventListener('pointermove', (event) => {
        if (!state.spec) {
            return;
        }
        const point = eventPoint(event);
        if (state.drag) {
            const dx = (state.drag.startX - event.clientX) / canvas.clientWidth
                * (state.drag.xmax - state.drag.xmin);
            const dy = (state.drag.startY - event.clientY) / canvas.clientHeight
                * (state.drag.ymax - state.drag.ymin);
            state.view.xmin = state.drag.xmin + dx;
            state.view.xmax = state.drag.xmax + dx;
            state.view.ymin = state.drag.ymin + dy;
            state.view.ymax = state.drag.ymax + dy;
            xminInput.value = state.view.xmin;
            xmaxInput.value = state.view.xmax;
            yminInput.value = state.view.ymin;
            ymaxInput.value = state.view.ymax;
            draw();
        } else {
            state.pointer = point;
            draw({ legend: false, table: false });
        }
    });

    canvas.addEventListener('pointerup', (event) => {
        state.drag = null;
        try {
            canvas.releasePointerCapture(event.pointerId);
        } catch {
            // Ignore pointers that are no longer captured.
        }
    });

    canvas.addEventListener('pointerleave', () => {
        state.pointer = null;
        draw({ legend: false, table: false });
    });

    function inputsFromSpec(spec) {
        textarea.value = spec.expressions.map((expression) => expression.latex).join('\n');
        paramName.value = spec.parameter.name;
        paramMin.value = spec.parameter.min;
        paramMax.value = spec.parameter.max;
        paramValue.value = spec.parameter.value;
        xminInput.value = spec.xMin;
        xmaxInput.value = spec.xMax;
        yminInput.value = spec.yMin;
        ymaxInput.value = spec.yMax;
    }

    async function loadHistory(id) {
        setStatus('Loading saved graph...');
        const response = await fetch(`/graph/load/${id}/`);
        if (!response.ok) {
            throw new Error('Could not load this graph.');
        }
        const data = await response.json();
        inputsFromSpec(data.spec);
        state.spec = data.spec;
        state.parsedExpressions = data.spec.expressions.map((expression) => parseExpression(expression.expression));
        state.view = {
            xmin: data.spec.xMin,
            xmax: data.spec.xMax,
            ymin: data.spec.yMin,
            ymax: data.spec.yMax,
        };
        state.historyId = data.entry_id;
        setError(null);
        setStatus(`Loaded graph #${data.entry_id}.`);
        setHidden(saveToolbar, false);
        stopAnimation();
        draw();
    }

    async function saveGraph() {
        if (saveToolbar?.dataset.anonymous === 'true') {
            window.alert('Sign in or create an account to save this graph.');
            return;
        }
        if (!state.spec) {
            readSpecFromInputs();
        }
        const spec = collectSpec();
        state.spec = spec;
        state.parsedExpressions = spec.expressions.map((expression) => parseExpression(expression.expression));
        state.view = {
            xmin: spec.xMin,
            xmax: spec.xMax,
            ymin: spec.yMin,
            ymax: spec.yMax,
        };
        validateSpec(spec);
        const response = await fetch('/graph/save/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken,
            },
            body: JSON.stringify({ spec }),
        });
        let data = {};
        try {
            data = await response.json();
        } catch {
            // Keep the generic error.
        }
        if (!response.ok) {
            throw new Error(data.error || 'Could not save this graph.');
        }
        state.historyId = data.entry_id;
        setStatus(`Saved graph #${data.entry_id}. Open it from History.`);
    }

    function validateSpec(spec) {
        parseExpressions(
            spec.expressions.map((expression) => expression.latex).join('\n'),
            spec.parameter.name,
        );
        if (spec.xMax <= spec.xMin || spec.yMax <= spec.yMin) {
            throw new Error('Axis maximums must be greater than minimums.');
        }
        if (spec.parameter.max < spec.parameter.min) {
            throw new Error('Parameter max must be at least min.');
        }
        if (spec.parameter.value < spec.parameter.min || spec.parameter.value > spec.parameter.max) {
            throw new Error('Parameter value must be within its range.');
        }
    }

    plotButton.addEventListener('click', plot);
    resetButton.addEventListener('click', resetView);
    playButton.addEventListener('click', toggleAnimation);
    saveButton.addEventListener('click', () => {
        saveGraph().catch((error) => {
            setError(error.message);
            setStatus('Could not save this graph.');
        });
    });

    [paramMin, paramMax, paramValue, xminInput, xmaxInput, yminInput, ymaxInput].forEach((input) => {
        input.addEventListener('change', () => {
            if (readSpecFromInputs()) {
                draw();
            }
        });
    });
    textarea.addEventListener('change', () => {
        if (readSpecFromInputs()) {
            draw();
        }
    });

    const params = new URLSearchParams(location.search);
    const historyId = params.get('history');
    if (historyId) {
        loadHistory(historyId).catch((error) => {
            setError(error.message);
            setStatus('Could not load that graph.');
        });
    } else {
        state.spec = collectSpec();
        state.parsedExpressions = state.spec.expressions.map((expression) => parseExpression(expression.expression));
        state.view = {
            xmin: state.spec.xMin,
            xmax: state.spec.xMax,
            ymin: state.spec.yMin,
            ymax: state.spec.yMax,
        };
        setHidden(saveToolbar, false);
        draw();
    }

    if (saveToolbar?.dataset.anonymous === 'true') {
        saveButton?.setAttribute('aria-disabled', 'true');
    }

    window.addEventListener('resize', () => {
        if (state.spec) {
            draw();
        }
    });
})();