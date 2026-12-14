function timeEditor(editor) {
    const fallback = editor.querySelector("[data-time-fallback]");
    const field = fallback.querySelector("input");
    const controls = editor.querySelector("[data-time-controls]");
    const picker = controls.querySelector("[data-time-picker]");
    const chips = controls.querySelector("[data-time-chips]");
    const clear = controls.querySelector("[data-clear-times]");
    const summary = editor.closest("[data-schedule-day]")?.querySelector("[data-day-summary]");
    const starts = new Set(field.value.split(",").map(time => time.trim()).filter(Boolean));
    const validTime = /^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/;

    function displayTime(time) {
        const [hour, minute] = time.split(":");
        return (Number(hour) % 12 || 12) + ":" + minute + (Number(hour) < 12 ? " AM" : " PM");
    }

    function render() {
        const sorted = [...starts].sort();
        field.value = sorted.join(", ");
        chips.replaceChildren();
        clear.hidden = sorted.length === 0;
        if (summary) {
            const preview = sorted.slice(0, 3).map(displayTime).join(" · ");
            const remaining = sorted.length > 3 ? " +" + (sorted.length - 3) : "";
            summary.textContent = sorted.length ? preview + remaining : "Closed";
            summary.classList.toggle("is-closed", !sorted.length);
        }

        for (const time of sorted) {
            const item = document.createElement("li");
            const remove = document.createElement("button");
            remove.type = "button";
            remove.textContent = displayTime(time) + " ×";
            remove.setAttribute("aria-label", "Remove " + displayTime(time) + " from " + editor.dataset.timeLabel);
            remove.addEventListener("click", () => {
                starts.delete(time);
                render();
                picker.focus();
            });
            item.append(remove);
            chips.append(item);
        }
    }

    function addTime() {
        if (validTime.test(picker.value) && picker.checkValidity()) {
            starts.add(picker.value);
            picker.value = "";
            render();
        }
    }

    function replace(next) {
        starts.clear();
        next.forEach(time => starts.add(time));
        picker.value = "";
        fallback.hidden = true;
        controls.hidden = false;
        render();
    }

    // Keep a malformed submitted value visible next to its server-side error.
    if ([...starts].every(time => validTime.test(time))) replace([...starts]);
    controls.querySelector("[data-add-time]").addEventListener("click", () => {
        addTime();
        picker.focus();
    });
    clear.addEventListener("click", () => {
        replace([]);
        picker.focus();
    });
    picker.addEventListener("keydown", event => {
        if (event.key === "Enter") {
            event.preventDefault();
            addTime();
        }
    });
    field.form.addEventListener("submit", () => {
        if (picker.checkVisibility()) addTime();
    });
    return {field, picker, replace};
}

const weekly = document.querySelector("[data-weekly-schedule]");
const dateSchedule = document.querySelector("[data-date-schedule]");
const editors = new Map();
for (const editor of document.querySelectorAll("[data-time-editor]")) {
    editors.set(editor.closest("[data-schedule-day]")?.dataset.scheduleDay ?? "date", timeEditor(editor));
}

if (weekly) {
    const bulk = weekly.querySelector("[data-schedule-bulk]");
    const days = [...bulk.querySelectorAll("[data-bulk-day]")];
    const first = bulk.querySelector("[data-first-start]");
    const last = bulk.querySelector("[data-last-start]");
    const interval = bulk.querySelector("[data-start-interval]");
    const status = bulk.querySelector("[data-bulk-feedback]");
    const presets = [...bulk.querySelectorAll("[data-day-set]")];
    const matches = (preset, day) => preset === "all" || (preset === "weekdays" ? Number(day.value) < 5 : Number(day.value) >= 5);
    const minutes = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3));
    const clock = value => String(Math.floor(value / 60)).padStart(2, "0") + ":" + String(value % 60).padStart(2, "0");
    const updatePresets = () => {
        for (const preset of presets) {
            preset.setAttribute("aria-pressed", String(days.every(day => day.checked === matches(preset.dataset.daySet, day))));
        }
    };

    for (const preset of presets) {
        preset.addEventListener("click", () => {
            days.forEach(day => { day.checked = matches(preset.dataset.daySet, day); });
            updatePresets();
        });
    }
    days.forEach(day => day.addEventListener("change", updatePresets));

    function applyStarts() {
        const selected = days.filter(day => day.checked);
        const start = minutes(first.value);
        const end = minutes(last.value);
        const step = Number(interval.value);
        status.classList.remove("is-error");
        if (!selected.length) {
            status.textContent = "Select at least one day.";
            status.classList.add("is-error");
            days[0].focus();
            return;
        }
        if (!first.value || !last.value || start > end || !first.checkValidity() || !last.checkValidity() || !step) {
            status.textContent = "Choose a last start at or after the first. Noon is 12 PM. For midnight, add 12 AM on the next day.";
            status.classList.add("is-error");
            (first.value ? last : first).focus();
            return;
        }
        const starts = [];
        for (let value = start; value <= end; value += step) starts.push(clock(value));
        selected.forEach(day => editors.get(day.value).replace(starts));
        const timeLabel = starts.length === 1 ? "start time" : "start times";
        const dayLabel = selected.length === 1 ? "day" : "days";
        status.textContent = starts.length + " " + timeLabel + " applied to " + selected.length + " " + dayLabel + ". Save weekly hours to publish.";
    }

    bulk.querySelector("[data-apply-starts]").addEventListener("click", applyStarts);
    bulk.addEventListener("keydown", event => {
        if (event.key === "Enter" && event.target.type === "time") {
            event.preventDefault();
            applyStarts();
        }
    });
    updatePresets();
    bulk.hidden = false;
}

if (dateSchedule) {
    const mode = dateSchedule.elements.mode;
    const custom = dateSchedule.querySelector("[data-custom-times]");
    const save = dateSchedule.querySelector("[data-save-date]");
    const chooser = document.querySelector("[data-schedule-date-picker]");
    const dateFeedback = document.querySelector("[data-date-picker-feedback]");
    const labels = {weekly: "Use weekly hours", available: "Save custom hours", leave: "Save leave day"};
    const updateMode = () => {
        custom.hidden = mode.value !== "available";
        save.textContent = labels[mode.value] || "Save date schedule";
    };
    for (const radio of mode) radio.addEventListener("change", updateMode);
    updateMode();
    const checkSelectedDate = () => {
        const changed = chooser.elements.day.value !== dateSchedule.elements.day.value;
        dateFeedback.hidden = !changed;
        save.disabled = changed;
    };
    chooser.elements.day.addEventListener("input", checkSelectedDate);
    checkSelectedDate();

    const snapshot = () => JSON.stringify([
        mode.value, ...[...editors.values()].map(({field, picker}) => [field.value, picker.value]),
    ]);
    const current = snapshot();
    const confirmDateChange = event => {
        if (snapshot() !== current && !window.confirm("Switch dates and discard your unsaved schedule changes?")) {
            event.preventDefault();
        }
    };
    chooser.addEventListener("submit", confirmDateChange);
    document.querySelectorAll("[data-view-leave]").forEach(link => link.addEventListener("click", confirmDateChange));
}
