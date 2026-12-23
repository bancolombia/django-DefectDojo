(function () {
    "use strict";

    const root = document.getElementById("hc-metrics-dashboard");
    if (!root) return;

    const form = document.getElementById("hc-metrics-filters");
    const results = document.getElementById("hc-metrics-results");
    const loading = document.getElementById("hc-metrics-loading");
    const error = document.getElementById("hc-metrics-error");
    const apply = document.getElementById("hc-metrics-apply");
    const colors = ["#337ab7", "#398439", "#a94442"];
    const plots = [];
    let activeRequest;

    function text(id, value) {
        document.getElementById(id).textContent = value;
    }

    function escapeLabel(value) {
        const element = document.createElement("span");
        element.textContent = String(value);
        return element.innerHTML;
    }

    function table(id, headers, rows) {
        const container = document.getElementById(id);
        container.replaceChildren();
        if (!rows.length) {
            container.textContent = "No recorded data.";
            return;
        }
        const element = document.createElement("table");
        element.className = "table table-striped table-condensed";
        const heading = element.createTHead().insertRow();
        headers.forEach(label => {
            const cell = document.createElement("th");
            cell.scope = "col";
            cell.textContent = label;
            heading.appendChild(cell);
        });
        const body = element.createTBody();
        rows.forEach(values => {
            const row = body.insertRow();
            values.forEach(value => {
                row.insertCell().textContent = value === null ? "No data" : String(value);
            });
        });
        container.appendChild(element);
    }

    function chart(id, labels, datasets, horizontal) {
        const element = document.getElementById(id + "-chart");
        element.replaceChildren();
        let legend = document.getElementById(id + "-legend");
        if (!legend) {
            legend = document.createElement("div");
            legend.id = id + "-legend";
            legend.className = "hc-metrics-legend";
            element.insertAdjacentElement("afterend", legend);
        }
        legend.replaceChildren();
        table(id + "-table", ["Category", ...datasets.map(item => item.label)],
            labels.map((label, index) => [label, ...datasets.map(item => item.values[index])]));
        if (!labels.length || !datasets.some(item => item.values.some(value => value > 0))) {
            element.textContent = "No recorded data for this chart.";
            return;
        }
        const tickStep = horizontal ? 1 : Math.max(1, Math.ceil(labels.length / Math.max(2, Math.floor(element.clientWidth / 110))));
        const ticks = labels.map((label, index) => [index, escapeLabel(label)]).filter(
            (tick, index) => index % tickStep === 0);
        const width = 0.7 / datasets.length;
        const series = datasets.map((item, index) => ({
            label: escapeLabel(item.label),
            color: colors[index % colors.length],
            data: item.values.map((value, position) => {
                const offset = position - 0.35 + width * (index + 0.5);
                return horizontal ? [value, offset] : [offset, value];
            }),
            bars: {show: true, horizontal: horizontal, barWidth: width, align: "center"}
        }));
        const categoryAxis = {ticks: ticks, min: -0.5, max: labels.length - 0.5};
        const numericAxis = {min: 0, tickDecimals: 0};
        plots.push($.plot($(element), series, {
            xaxis: horizontal ? numericAxis : categoryAxis,
            yaxis: horizontal ? categoryAxis : numericAxis,
            grid: {borderWidth: 1, borderColor: "#ddd"},
            legend: {show: datasets.length > 1, container: $(legend), noColumns: datasets.length}
        }));
    }

    function countChart(id, entries) {
        chart(id, entries.map(item => item[0]), [
            {label: "Requests", values: entries.map(item => item[1])}
        ], true);
    }

    function render(data) {
        if (typeof $.plot !== "function") {
            throw new Error("The chart library could not be loaded. Reload the page to retry.");
        }
        plots.splice(0).forEach(plot => plot.shutdown());
        results.hidden = false;
        const summary = data.summary;
        root.querySelectorAll("[data-summary]").forEach(element => {
            element.textContent = summary[element.dataset.summary];
        });
        root.querySelectorAll("[data-snapshot]").forEach(element => {
            element.textContent = data.current_snapshot[element.dataset.snapshot];
        });
        text("hc-awaiting-approval", summary.ingress_confirmed_pending + summary.removal_selected_pending);
        root.querySelector("[data-snapshot='available_approvals']").classList.toggle(
            "text-danger", data.current_snapshot.available_approvals < 0);
        text("hc-metrics-metadata", "Updated: " + data.metadata.generated_at + " | Timezone: " + data.metadata.timezone);
        text("hc-execution-start", "Latest execution start: " + (
            data.current_snapshot.execution_started_at || "Not configured; current scope includes all requests."
        ));
        text("hc-metrics-semantics",
            "Both monthly perspectives are always shown. Summary, distributions, aging, criteria and timings describe requests created in the selected dates and their current results, including later decisions. Recorded activity independently counts changes made in the selected dates, even for requests created earlier.");
        const empty = summary.requests === 0 && data.activity.events === 0;
        document.getElementById("hc-metrics-empty").hidden = !empty;
        document.getElementById("hc-metrics-analytics").hidden = empty;
        if (empty) return;

        chart("hc-series", data.series.cohort.map(row => row.period), [
            {label: "Requests", values: data.series.cohort.map(row => row.requests)},
            {label: "Ingress approved", values: data.series.cohort.map(row => row.ingress_approved)},
            {label: "Removal approved", values: data.series.cohort.map(row => row.removal_approved)}
        ], false);
        chart("hc-activity-series", data.series.activity.map(row => row.period), [
            {label: "Status changes", values: data.series.activity.map(row => row.events)},
            {label: "Ingress approved", values: data.series.activity.map(row => row.ingress_approved)},
            {label: "Removal approved", values: data.series.activity.map(row => row.removal_approved)}
        ], false);
        countChart("hc-demand", [
            ["Automatic", summary.automatic_postulations],
            ["Manual", summary.manual_postulations],
            ["Carried over", summary.carried_over_ingress]
        ]);
        countChart("hc-decisions", [
            ["Ingress confirmed", summary.ingress_confirmed_pending],
            ["Ingress approved", summary.ingress_approved],
            ["Ingress not approved", summary.ingress_not_approved],
            ["Removal selected", summary.removal_selected_pending],
            ["Removal approved", summary.removal_approved],
            ["Continuity", summary.continuities]
        ]);
        countChart("hc-status", data.distributions.status.map(row => [row.status, row.requests]));
        countChart("hc-criticality", data.distributions.business_criticality.map(
            row => [row.business_criticality || "Not recorded", row.requests]));
        const buckets = ["up_to_7_days", "over_7_to_15_days", "over_15_to_30_days", "over_30_days"];
        chart("hc-aging", ["Up to 7 days", "Over 7 to 15 days", "Over 15 to 30 days", "Over 30 days"],
            ["Pending", "Reviewed"].map(state => ({
                label: state, values: buckets.map(bucket => data.aging[state][bucket])
            })), true);

        const timingRows = [];
        ["ingress", "removal"].forEach(kind => {
            [["creation_to_review", "Creation to review"], ["review_to_approval", "Review to approval"]].forEach(stage => {
                const timing = data.timings[kind][stage[0]];
                timingRows.push([kind, stage[1], timing.samples, timing.median_days, timing.p90_days]);
            });
        });
        table("hc-timings-table", ["Type", "Stage", "Samples", "Median days", "P90 days"], timingRows);
        table("hc-activity-table", ["Recorded activity", "Count"], [
            ["Events", data.activity.events],
            ["Unique requests", data.activity.requests],
            ["Unique products", data.activity.products],
            ["Ingress reviewed", data.activity.ingress_reviewed],
            ["Ingress approved", data.activity.ingress_approved],
            ["Ingress rejected / closed", data.activity.ingress_rejected],
            ["Removal reviewed", data.activity.removal_reviewed],
            ["Removal approved", data.activity.removal_approved],
            ["Continuity / closed removal", data.activity.removal_rejected],
            ["Returned to pending", data.activity.returned_to_pending]
        ]);
        table("hc-product-types-table", ["Product type", "Requests", "Unique products"],
            data.distributions.product_type.map(row => [
                row.product__prod_type__name, row.requests, row.products
            ]));
        [["manual_postulation", "hc-manual-criteria-table"], ["ingress_confirmation", "hc-confirmation-criteria-table"]].forEach(item => {
            table(item[1], ["Criterion", "Requests"], data.criteria[item[0]].map(row => [row.criterion, row.requests]));
        });
    }

    async function load(params) {
        if (activeRequest) activeRequest.abort();
        const controller = new AbortController();
        activeRequest = controller;
        results.hidden = true;
        error.hidden = true;
        loading.hidden = false;
        apply.disabled = true;
        root.setAttribute("aria-busy", "true");
        try {
            const filters = Object.fromEntries(params);
            if (filters.product_type) filters.product_type = Number(filters.product_type);
            const response = await fetch(root.dataset.endpoint, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    Accept: "application/json",
                    "Content-Type": "application/json",
                    "X-CSRFToken": root.dataset.csrfToken
                },
                body: JSON.stringify(filters),
                signal: controller.signal
            });
            if (response.status === 401 || response.status === 403) {
                throw new Error("Access denied or session expired. Sign in with the Metrics Panel Admin permission.");
            }
            if (!response.headers.get("content-type")?.includes("application/json")) {
                throw new Error("Unexpected server response. Check your session and retry.");
            }
            const payload = await response.json();
            if (!response.ok || payload.status !== "success") {
                throw new Error((payload.message || "Unable to load metrics.") + " " + JSON.stringify(payload.data));
            }
            if (controller.signal.aborted) return;
            render(payload.data);
            history.replaceState(null, "", window.location.pathname + (params.size ? "?" + params.toString() : ""));
        } catch (failure) {
            if (controller.signal.aborted) return;
            results.hidden = true;
            error.textContent = "Unable to load metrics. " + failure.message;
            error.hidden = false;
        } finally {
            if (activeRequest === controller) {
                loading.hidden = true;
                apply.disabled = false;
                root.setAttribute("aria-busy", "false");
            }
        }
    }

    form.addEventListener("submit", event => {
        event.preventDefault();
        const from = form.elements.namedItem("date_from");
        const to = form.elements.namedItem("date_to");
        to.setCustomValidity(from.value && to.value && from.value > to.value
            ? "End date must be on or after start date." : "");
        if (!form.reportValidity()) return;
        const params = new URLSearchParams();
        new FormData(form).forEach((value, key) => {
            if (value) params.set(key, value);
        });
        load(params);
    });
    form.addEventListener("input", () => form.elements.namedItem("date_to").setCustomValidity(""));
    document.getElementById("hc-metrics-clear").addEventListener("click", () => {
        form.reset();
        form.elements.namedItem("date_to").setCustomValidity("");
        $(form).find("select").selectpicker("refresh");
        form.requestSubmit();
    });
    const initial = new URLSearchParams(window.location.search);
    initial.delete("date_basis");
    initial.delete("group_by");
    initial.forEach((value, key) => {
        const input = form.elements.namedItem(key);
        if (input) input.value = value;
    });
    $(form).find("select").selectpicker("refresh");
    load(initial);
}());
