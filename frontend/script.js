/* =========================================================
   TELECOM MANAGEMENT SYSTEM - FRONTEND
   ---------------------------------------------------------
   Talks to the FastAPI backend and shows live SQL Server data.

   Rules this file follows:
   - Dashboard KPI cards come ONLY from GET /dashboard/summary
     (one source of truth, no conflicting numbers).
   - Data from the database is inserted with textContent,
     never innerHTML, so names/subjects can't break the page.
   - When the API is down, cards show "—" and an error message
     instead of a misleading 0.
   - Nothing is shown until someone logs in. Admins see every
     page; customers see only their own records (/me/... API).
========================================================= */

// Where the API is. Set in config.js:
//   local development -> http://127.0.0.1:8001
//   Docker / AWS      -> /api  (same address as the website)
const API = (window.TMS_CONFIG && window.TMS_CONFIG.apiUrl) || "http://127.0.0.1:8001";

// How long to wait for the API before giving up (milliseconds)
const REQUEST_TIMEOUT = 8000;

// How often to re-check the API connection (milliseconds)
const HEALTH_CHECK_INTERVAL = 15000;

// Which section is on screen right now
let currentSection = "dashboard";

// Remembers the last API state so we can auto-reload when it comes back
let apiWasOnline = null;

// The logged-in user ({UserID, Username, Role, CustomerID}) and their token
let currentUser = null;
let authToken = null;

const TOKEN_STORAGE_KEY = "tms_token";


// Role helpers
function isAdmin() {
    return currentUser !== null && currentUser.Role === "Admin";
}

function isCustomer() {
    return currentUser !== null && currentUser.Role === "Customer";
}

// Picks the right endpoint: admins use /bills, customers use /me/bills
function endpointFor(adminPath, customerPath) {
    return isCustomer() ? customerPath : adminPath;
}

// In a table row: a cell only administrators see (its column header
// has data-roles="admin"). For customers the cell is left out.
const SKIP = Symbol("skip");

function adminCell(value) {
    return isAdmin() ? (typeof value === "function" ? value() : value) : SKIP;
}


/* =========================================================
   HELPER - API REQUEST
========================================================= */

async function fetchAPI(endpoint, options = {}) {

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT);

    let response;

    try {
        const headers = { ...(options.headers || {}) };

        // Send the login token with every request
        if (authToken) {
            headers.Authorization = `Bearer ${authToken}`;
        }

        response = await fetch(`${API}${endpoint}`, {
            ...options,
            headers,
            signal: controller.signal
        });

    } catch (error) {
        // fetch() itself failed: server not running, wrong port,
        // CORS blocked, or timed out.
        console.error(`API Error [${endpoint}]:`, error);

        // Update the "API Connected/Offline" badge right away
        // instead of waiting for the next 15-second check.
        checkAPIConnection();

        throw new Error(
            error.name === "AbortError"
                ? "The API took too long to respond."
                : `Cannot reach the API at ${API}. Is Uvicorn running?`
        );

    } finally {
        clearTimeout(timer);
    }

    if (!response.ok) {
        // FastAPI sends errors as {"detail": "..."}
        let message = `Request failed (HTTP ${response.status})`;

        try {
            const body = await response.json();
            if (body && body.detail) {
                message = typeof body.detail === "string"
                    ? body.detail
                    : JSON.stringify(body.detail);
            }
        } catch (_) {
            // Response was not JSON - keep the generic message
        }

        console.error(`API Error [${endpoint}]: ${response.status} ${message}`);

        // Logged in, but the server no longer accepts the token
        // (expired, or the account was deleted) -> back to login
        if (response.status === 401 && authToken && !endpoint.startsWith("/auth/login")) {
            endSession(message);
        }

        const apiError = new Error(message);
        apiError.status = response.status;   // e.g. 409 = duplicate / conflict
        throw apiError;
    }

    return response.json();
}


// Sends JSON to the API (POST / PUT / DELETE) and returns the reply
function sendJSON(method, endpoint, data) {

    const options = { method };

    if (data !== undefined) {
        options.headers = { "Content-Type": "application/json" };
        options.body = JSON.stringify(data);
    }

    return fetchAPI(endpoint, options);
}


/* =========================================================
   HELPER - TOAST MESSAGES (small pop-ups, bottom right)
========================================================= */

function showToast(message, type = "success") {

    const container = document.getElementById("toast-container");
    if (!container) return;

    const toast = document.createElement("div");
    toast.className = "toast " + type;
    toast.textContent = message;

    container.appendChild(toast);

    setTimeout(() => toast.remove(), type === "error" ? 6000 : 3500);
}


/* =========================================================
   HELPERS - FORMATTING AND TABLE RENDERING
========================================================= */

function formatCurrency(value) {
    const number = Number(value ?? 0);

    return "₹" + number.toLocaleString("en-IN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
    });
}


function formatValue(value) {
    return value === null || value === undefined ? "" : String(value);
}


// Picks a badge colour for a status word
function badgeColour(status) {
    const s = String(status ?? "").toLowerCase().trim();

    if (["active", "paid", "resolved", "closed", "low"].includes(s)) return "green";
    if (["inactive", "overdue", "high"].includes(s)) return "red";
    if (["suspended", "unpaid", "in progress", "medium"].includes(s)) return "amber";
    if (["open", "admin"].includes(s)) return "blue";

    return "gray";
}


// A table cell that shows a coloured status badge
function badge(status) {
    return { badge: formatValue(status) };
}


/*
   Shows a single message row in a table (Loading / Empty / Error).
   type: "info" or "error"
*/
function setTableMessage(tbodyId, colCount, message, type = "info") {

    const tbody = document.getElementById(tbodyId);
    if (!tbody) return;

    const row = document.createElement("tr");
    row.className = type === "error" ? "table-message error" : "table-message";

    const cell = document.createElement("td");
    cell.colSpan = colCount;
    cell.textContent = message;

    row.appendChild(cell);
    tbody.replaceChildren(row);
}


/*
   Fills a table body safely.
   rowToCells(item) must return an array. Each entry is either
   plain text, badge(text) for a coloured status badge, or a
   DOM element (such as buttons).
*/
function renderTable(tbodyId, colCount, items, emptyMessage, rowToCells) {

    const tbody = document.getElementById(tbodyId);
    if (!tbody) return;

    if (!Array.isArray(items) || items.length === 0) {
        setTableMessage(tbodyId, colCount, emptyMessage);
        return;
    }

    const rows = items.map(item => {

        const row = document.createElement("tr");

        rowToCells(item).filter(value => value !== SKIP).forEach(value => {

            const cell = document.createElement("td");

            if (value instanceof Node) {
                // A ready-made element, e.g. Edit/Delete buttons
                cell.appendChild(value);
            } else if (value && typeof value === "object" && "badge" in value) {
                const span = document.createElement("span");
                span.className = "badge " + badgeColour(value.badge);
                span.textContent = value.badge;
                cell.appendChild(span);
            } else {
                cell.textContent = formatValue(value);
            }

            row.appendChild(cell);
        });

        return row;
    });

    tbody.replaceChildren(...rows);

    // Keep any search text the user typed applied to the new rows
    applyTableSearch(tbodyId);
}


/* =========================================================
   NAVIGATION
========================================================= */

const SECTION_TITLES = {
    account: "My Account",
    dashboard: "Dashboard",
    customers: "Customers",
    sims: "SIM Cards",
    plans: "Plans",
    recharges: "Recharges",
    bills: "Bills",
    payments: "Payments",
    tickets: "Support Tickets",
    usage: "Data Usage",
    churn: "Churn Risk",
    assistant: "AI Assistant",
    users: "Users & Logins"
};

// Page titles a customer sees instead
const CUSTOMER_TITLES = {
    sims: "My SIM Cards",
    recharges: "My Recharges",
    bills: "My Bills",
    payments: "My Payments",
    tickets: "My Support Tickets",
    usage: "My Usage"
};

// Who may open each page
const SECTION_ROLES = {
    account: ["Customer"],
    dashboard: ["Admin"],
    customers: ["Admin"],
    sims: ["Admin", "Customer"],
    plans: ["Admin", "Customer"],
    recharges: ["Admin", "Customer"],
    bills: ["Admin", "Customer"],
    payments: ["Admin", "Customer"],
    tickets: ["Admin", "Customer"],
    usage: ["Admin", "Customer"],
    churn: ["Admin"],
    assistant: ["Admin", "Customer"],
    users: ["Admin"]
};


// First page after logging in
function homeSection() {
    return isCustomer() ? "account" : "dashboard";
}


// Which function loads the data for each section
const SECTION_LOADERS = {
    account: loadAccount,
    users: loadUsers,
    assistant: loadAssistant,
    dashboard: loadDashboard,
    customers: loadCustomers,
    sims: loadSIMs,
    plans: loadPlans,
    recharges: loadRecharges,
    bills: loadBills,
    payments: loadPayments,
    tickets: loadTickets,
    usage: loadUsage,
    churn: loadChurn
};


function showSection(sectionId) {

    // Not logged in: nothing to show yet
    if (!currentUser) return;

    // Unknown page, or a page this role may not open -> home page
    const allowed = SECTION_ROLES[sectionId];

    if (!allowed || !allowed.includes(currentUser.Role)) {
        sectionId = homeSection();
    }

    currentSection = sectionId;

    // Show only the selected section
    document.querySelectorAll(".section").forEach(section => {
        section.classList.toggle("active-section", section.id === sectionId);
    });

    // Highlight the matching sidebar link
    document.querySelectorAll(".nav-item").forEach(item => {
        item.classList.toggle("active", item.dataset.section === sectionId);
    });

    // Update page title
    const pageTitle = document.getElementById("page-title");
    if (pageTitle) {
        pageTitle.textContent = (isCustomer() && CUSTOMER_TITLES[sectionId]) || SECTION_TITLES[sectionId];
    }

    // Keep the section in the URL so a refresh stays on it
    if (location.hash !== "#" + sectionId) {
        history.replaceState(null, "", "#" + sectionId);
    }

    // Load fresh data for this section
    SECTION_LOADERS[sectionId]();
}


/* =========================================================
   DASHBOARD
========================================================= */

function loadDashboard() {
    loadDashboardSummary();
    loadRecentCustomers();
}


async function loadDashboardSummary() {

    const alertBox = document.getElementById("dashboard-alert");

    const cards = {
        customers: document.getElementById("total-customers"),
        sims: document.getElementById("total-sims"),
        payments: document.getElementById("total-payments"),
        tickets: document.getElementById("open-tickets"),
        rechargeRevenue: document.getElementById("kpi-recharge-revenue"),
        totalBilling: document.getElementById("kpi-total-billing"),
        unpaidBills: document.getElementById("kpi-unpaid-bills"),
        outstanding: document.getElementById("kpi-outstanding")
    };

    try {

        const data = await fetchAPI("/dashboard/summary");

        console.log("Dashboard Summary:", data);

        // Key names match main.py -> dashboard_summary()
        cards.customers.textContent = data.TotalCustomers ?? 0;
        cards.sims.textContent = data.ActiveSIMCards ?? 0;
        cards.payments.textContent = formatCurrency(data.TotalPayments);
        cards.tickets.textContent = data.OpenSupportTickets ?? 0;
        cards.rechargeRevenue.textContent = formatCurrency(data.TotalRechargeRevenue);
        cards.totalBilling.textContent = formatCurrency(data.TotalBilling);
        cards.unpaidBills.textContent = data.UnpaidBills ?? 0;
        cards.outstanding.textContent = formatCurrency(data.OutstandingAmount);

        if (alertBox) alertBox.hidden = true;

    } catch (error) {

        console.error("Dashboard Summary Error:", error);

        // Show "—", not 0, so nobody mistakes an outage for real data
        Object.values(cards).forEach(card => {
            if (card) card.textContent = "—";
        });

        if (alertBox) {
            alertBox.textContent = "Could not load dashboard data: " + error.message;
            alertBox.hidden = false;
        }
    }
}


async function loadRecentCustomers() {

    try {

        const customers = await fetchAPI("/customers");

        // Newest 5 customers (highest IDs first)
        const recent = [...customers]
            .sort((a, b) => (b.CustomerID ?? 0) - (a.CustomerID ?? 0))
            .slice(0, 5);

        renderTable("recent-customers", 4, recent, "No customers found", c => [
            c.CustomerID,
            `${formatValue(c.FirstName)} ${formatValue(c.LastName)}`.trim(),
            c.Phone,
            c.City
        ]);

    } catch (error) {

        console.error("Recent Customers Error:", error);
        setTableMessage("recent-customers", 4, "Failed to load customers: " + error.message, "error");
    }
}


/* =========================================================
   CUSTOMERS
========================================================= */

async function loadCustomers() {

    try {

        const customers = await fetchAPI("/customers");

        console.log("Customers:", customers);

        renderTable("customers-table", 7, customers, "No customers found", c => [
            c.CustomerID,
            `${formatValue(c.FirstName)} ${formatValue(c.LastName)}`.trim(),
            c.Phone,
            c.Email,
            c.City,
            c.RegistrationDate,
            customerActionButtons(c)
        ]);


    } catch (error) {

        console.error("Customer Error:", error);
        setTableMessage("customers-table", 7, "Failed to load customers: " + error.message, "error");
    }
}


/* =========================================================
   CUSTOMER MANAGEMENT - ADD / EDIT / DELETE
   ---------------------------------------------------------
   Uses the existing API endpoints:
     POST   /customers          -> add
     PUT    /customers/{id}     -> edit
     DELETE /customers/{id}     -> delete (blocked if the
                                   customer has SIMs/bills/tickets)
========================================================= */

// null = adding a new customer, a number = editing that customer
let editingCustomerId = null;

const CUSTOMER_FIELDS = ["FirstName", "LastName", "Phone", "Email", "City"];


/* ---------- Shared form helpers (used by every form) ---------- */

// Builds the "Edit" + "Delete" buttons for one table row
function actionButtons(onEdit, onDelete) {

    const wrapper = document.createElement("div");
    wrapper.className = "row-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "small-btn";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", onEdit);

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "small-btn danger";
    deleteBtn.textContent = "Delete";
    deleteBtn.addEventListener("click", () => onDelete(deleteBtn));

    wrapper.append(editBtn, deleteBtn);
    return wrapper;
}


// Removes all red error messages from a form
function clearFormErrors(form) {

    form.querySelectorAll(".form-field").forEach(field => {
        field.classList.remove("invalid");
        field.querySelector(".field-error").textContent = "";
    });

    const box = form.querySelector(".form-error");
    if (box) {
        box.hidden = true;
        box.textContent = "";
    }
}


// Shows a message from the API at the top of a form
function showFormError(form, message) {

    const box = form.querySelector(".form-error");
    if (!box) return;

    box.textContent = message;
    box.hidden = false;
}


/* ---------- Customers ---------- */

function customerActionButtons(customer) {
    return actionButtons(
        () => openCustomerForm(customer),
        button => deleteCustomer(customer, button)
    );
}


function openCustomerForm(customer = null) {

    const dialog = document.getElementById("customer-dialog");
    const form = document.getElementById("customer-form");

    editingCustomerId = customer ? customer.CustomerID : null;

    document.getElementById("customer-form-title").textContent =
        customer ? `Edit Customer #${customer.CustomerID}` : "Add Customer";

    document.getElementById("customer-save-btn").textContent =
        customer ? "Save Changes" : "Add Customer";

    // Fill the form (empty when adding)
    CUSTOMER_FIELDS.forEach(field => {
        form.elements[field].value = customer ? formatValue(customer[field]) : "";
    });

    clearCustomerFormErrors();
    dialog.showModal();
    form.elements.FirstName.focus();
}


function closeCustomerForm() {
    document.getElementById("customer-dialog").close();
}


function clearCustomerFormErrors() {
    clearFormErrors(document.getElementById("customer-form"));
}


function setFieldError(form, fieldName, message) {
    const field = form.elements[fieldName].closest(".form-field");
    field.classList.add("invalid");
    field.querySelector(".field-error").textContent = message;
}


// Checks the form in the browser before sending it to the API.
// The backend checks the same rules again, so it is safe either way.
function validateCustomerForm(form) {

    const data = {};
    CUSTOMER_FIELDS.forEach(f => data[f] = form.elements[f].value.trim());

    let ok = true;

    if (!data.FirstName) { setFieldError(form, "FirstName", "Required"); ok = false; }
    if (!data.LastName)  { setFieldError(form, "LastName", "Required"); ok = false; }
    if (!data.City)      { setFieldError(form, "City", "Required"); ok = false; }

    if (!/^\d{10}$/.test(data.Phone)) {
        setFieldError(form, "Phone", "Enter exactly 10 digits");
        ok = false;
    }

    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(data.Email)) {
        setFieldError(form, "Email", "Enter a valid email address");
        ok = false;
    }

    return ok ? data : null;
}


async function saveCustomer(event) {

    event.preventDefault();

    const form = event.target;
    const saveBtn = document.getElementById("customer-save-btn");

    clearCustomerFormErrors();

    const data = validateCustomerForm(form);
    if (!data) return;

    const isEdit = editingCustomerId !== null;

    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";

    try {

        if (isEdit) {
            await sendJSON("PUT", `/customers/${editingCustomerId}`, data);
            showToast(`Customer #${editingCustomerId} updated`);
        } else {
            const result = await sendJSON("POST", "/customers", data);
            showToast(`Customer #${result.CustomerID} added`);
        }

        closeCustomerForm();
        loadCustomers();

    } catch (error) {

        // Show the API's message inside the form, e.g.
        // "Phone number already belongs to another customer"
        showFormError(form, error.message);

        if (error.status === 409) {
            const msg = error.message.toLowerCase();
            if (msg.includes("phone")) setFieldError(form, "Phone", "Already used");
            if (msg.includes("email")) setFieldError(form, "Email", "Already used");
        }

    } finally {

        saveBtn.disabled = false;
        saveBtn.textContent = isEdit ? "Save Changes" : "Add Customer";
    }
}


async function deleteCustomer(customer, button) {

    const name = `${formatValue(customer.FirstName)} ${formatValue(customer.LastName)}`.trim();

    const confirmed = confirm(
        `Delete customer #${customer.CustomerID} (${name})?\n\nThis cannot be undone.`
    );

    if (!confirmed) return;

    button.disabled = true;

    try {

        await sendJSON("DELETE", `/customers/${customer.CustomerID}`);
        showToast(`Customer #${customer.CustomerID} deleted`);
        loadCustomers();

    } catch (error) {

        // e.g. "Customer cannot be deleted because 1 SIM card(s) are associated..."
        showToast(error.message, "error");
        button.disabled = false;
    }
}


/* =========================================================
   SIM CARDS
========================================================= */

async function loadSIMs() {

    try {

        const sims = await fetchAPI(endpointFor("/simcards", "/me/simcards"));

        console.log("SIM Cards:", sims);

        renderTable("sims-table", isAdmin() ? 7 : 6, sims, "No SIM cards found", sim => [
            sim.SIMID,
            sim.SIMNumber,
            adminCell(() => customerCell(sim.CustomerName, sim.CustomerID)),
            sim.PlanName || `#${formatValue(sim.PlanID)}`,
            sim.ActivationDate,
            badge(sim.Status),
            isAdmin()
                ? actionButtons(
                    () => openSIMForm(sim),
                    button => deleteSIM(sim, button)
                )
                : rechargeButton(sim)
        ]);

    } catch (error) {

        console.error("SIM Error:", error);
        setTableMessage("sims-table", isAdmin() ? 7 : 6, "Failed to load SIM cards: " + error.message, "error");
    }
}


/* =========================================================
   SIM CARD MANAGEMENT - ADD / EDIT / DELETE
   ---------------------------------------------------------
     POST   /simcards        -> add (all fields)
     PUT    /simcards/{id}   -> edit customer, plan, status
     DELETE /simcards/{id}   -> delete (blocked if the SIM has
                                recharges or bills)
========================================================= */

// null = adding a new SIM, a number = editing that SIM
let editingSIMId = null;


// Today's date as YYYY-MM-DD in local time (for the date picker)
function todayISO() {
    const d = new Date();
    const pad = n => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}


// Fills a <select> with options. Keeps "selectedValue" selected.
function fillSelect(select, items, getValue, getLabel, placeholder, selectedValue) {

    const options = [new Option(placeholder, "")];

    items.forEach(item => {
        options.push(new Option(getLabel(item), String(getValue(item))));
    });

    select.replaceChildren(...options);
    select.value = selectedValue === undefined || selectedValue === null ? "" : String(selectedValue);
}


async function openSIMForm(sim = null) {

    const dialog = document.getElementById("sim-dialog");
    const form = document.getElementById("sim-form");
    const saveBtn = document.getElementById("sim-save-btn");

    editingSIMId = sim ? sim.SIMID : null;
    const isEdit = sim !== null;

    document.getElementById("sim-form-title").textContent =
        isEdit ? `Edit SIM Card #${sim.SIMID}` : "Add SIM Card";

    saveBtn.textContent = isEdit ? "Save Changes" : "Add SIM Card";

    clearFormErrors(form);

    // SIM number and activation date can only be set when adding
    form.elements.SIMNumber.value = isEdit ? formatValue(sim.SIMNumber) : "";
    form.elements.ActivationDate.value = isEdit ? formatValue(sim.ActivationDate).slice(0, 10) : todayISO();
    form.elements.SIMNumber.disabled = isEdit;
    form.elements.ActivationDate.disabled = isEdit;
    document.getElementById("sim-edit-note").hidden = !isEdit;

    form.elements.Status.value = isEdit ? sim.Status : "Active";

    // Show the form now, then load the dropdown lists
    form.elements.CustomerID.replaceChildren(new Option("Loading customers…", ""));
    form.elements.PlanID.replaceChildren(new Option("Loading plans…", ""));
    saveBtn.disabled = true;

    dialog.showModal();
    (isEdit ? form.elements.CustomerID : form.elements.SIMNumber).focus();

    try {

        const [customers, plans] = await Promise.all([
            fetchAPI("/customers"),
            fetchAPI("/plans")
        ]);

        fillSelect(
            form.elements.CustomerID,
            customers,
            c => c.CustomerID,
            c => `#${c.CustomerID} — ${formatValue(c.FirstName)} ${formatValue(c.LastName)} (${formatValue(c.Phone)})`,
            "Select a customer",
            isEdit ? sim.CustomerID : ""
        );

        fillSelect(
            form.elements.PlanID,
            plans,
            p => p.PlanID,
            p => `${formatValue(p.PlanName)} — ${formatValue(p.PlanType)}, ${formatCurrency(p.MonthlyPrice)}/month`,
            "Select a plan",
            isEdit ? sim.PlanID : ""
        );

        saveBtn.disabled = false;

    } catch (error) {

        showFormError(form, "Could not load customers and plans: " + error.message);
    }
}


function validateSIMForm(form, isEdit) {

    const data = {
        SIMNumber: form.elements.SIMNumber.value.trim(),
        ActivationDate: form.elements.ActivationDate.value,
        CustomerID: form.elements.CustomerID.value,
        PlanID: form.elements.PlanID.value,
        Status: form.elements.Status.value
    };

    let ok = true;

    if (!isEdit && !data.SIMNumber) {
        setFieldError(form, "SIMNumber", "Required");
        ok = false;
    }

    if (!isEdit && !data.ActivationDate) {
        setFieldError(form, "ActivationDate", "Required");
        ok = false;
    }

    if (!data.CustomerID) {
        setFieldError(form, "CustomerID", "Choose a customer");
        ok = false;
    }

    if (!data.PlanID) {
        setFieldError(form, "PlanID", "Choose a plan");
        ok = false;
    }

    if (!ok) return null;

    // The API expects numbers for the IDs
    data.CustomerID = Number(data.CustomerID);
    data.PlanID = Number(data.PlanID);

    return data;
}


async function saveSIM(event) {

    event.preventDefault();

    const form = event.target;
    const saveBtn = document.getElementById("sim-save-btn");
    const isEdit = editingSIMId !== null;

    clearFormErrors(form);

    const data = validateSIMForm(form, isEdit);
    if (!data) return;

    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";

    try {

        if (isEdit) {

            await sendJSON("PUT", `/simcards/${editingSIMId}`, {
                CustomerID: data.CustomerID,
                PlanID: data.PlanID,
                Status: data.Status
            });

            showToast(`SIM card #${editingSIMId} updated`);

        } else {

            const result = await sendJSON("POST", "/simcards", data);
            showToast(`SIM card #${result.SIMID} added`);
        }

        form.closest("dialog").close();
        loadSIMs();

    } catch (error) {

        showFormError(form, error.message);

        if (error.status === 409 && error.message.toLowerCase().includes("sim number")) {
            setFieldError(form, "SIMNumber", "Already used");
        }

    } finally {

        saveBtn.disabled = false;
        saveBtn.textContent = isEdit ? "Save Changes" : "Add SIM Card";
    }
}


async function deleteSIM(sim, button) {

    const confirmed = confirm(
        `Delete SIM card #${sim.SIMID} (${formatValue(sim.SIMNumber)})?\n\nThis cannot be undone.`
    );

    if (!confirmed) return;

    button.disabled = true;

    try {

        await sendJSON("DELETE", `/simcards/${sim.SIMID}`);
        showToast(`SIM card #${sim.SIMID} deleted`);
        loadSIMs();

    } catch (error) {

        // e.g. "SIM card cannot be deleted because 2 recharge(s) are associated with it"
        showToast(error.message, "error");
        button.disabled = false;
    }
}


/* =========================================================
   MORE SHARED HELPERS (used by the forms below)
========================================================= */

// Adds days to a YYYY-MM-DD date (used for "due in 15 days")
function addDaysISO(isoDate, days) {
    const [y, m, d] = isoDate.split("-").map(Number);
    const date = new Date(y, m - 1, d + days);
    const pad = n => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}


// "#3 — Dev Sharma (9876500004)" - used in customer dropdowns
function customerLabel(c) {
    return `#${c.CustomerID} — ${formatValue(c.FirstName)} ${formatValue(c.LastName)} (${formatValue(c.Phone)})`;
}


// "Dev Sharma (#3)" - used in tables
function customerCell(name, id) {
    return name ? `${name} (#${id})` : `#${formatValue(id)}`;
}


/*
   Runs a save for a pop-up form:
   - shows "Saving…" on the button while waiting
   - closes the pop-up when it worked
   - shows the API's error message inside the form when it failed
   Returns true when the save worked.
*/
async function runFormSave(form, saveBtn, work) {

    const idleText = saveBtn.textContent;

    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";

    try {
        await work();
        form.closest("dialog").close();
        return true;

    } catch (error) {
        showFormError(form, error.message);
        return false;

    } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = idleText;
    }
}


// Reloads whatever section is on screen (after a save)
function reloadCurrentSection() {
    SECTION_LOADERS[currentSection]();
}


// Reads a number input. Returns NaN when it is empty.
function numberValue(input) {
    return input.value.trim() === "" ? NaN : Number(input.value);
}


/* =========================================================
   PLANS
   ---------------------------------------------------------
     POST   /plans        -> add
     PUT    /plans/{id}   -> edit
     DELETE /plans/{id}   -> delete (blocked if SIMs use it)
========================================================= */

let editingPlanId = null;


async function loadPlans() {

    try {

        const plans = await fetchAPI("/plans");

        console.log("Plans:", plans);

        renderTable("plans-table", isAdmin() ? 9 : 7, plans, "No plans found", plan => [
            plan.PlanID,
            plan.PlanName,
            badge(plan.PlanType),
            formatCurrency(plan.MonthlyPrice),
            `${plan.DataAllowanceGB ?? 0} GB`,
            plan.VoiceMinutes ?? 0,
            plan.SMSCount ?? 0,
            adminCell(plan.SIMCount ?? 0),
            adminCell(() => actionButtons(
                () => openPlanForm(plan),
                button => deletePlan(plan, button)
            ))
        ]);

    } catch (error) {

        console.error("Plan Error:", error);
        setTableMessage("plans-table", isAdmin() ? 9 : 7, "Failed to load plans: " + error.message, "error");
    }
}


function openPlanForm(plan = null) {

    const form = document.getElementById("plan-form");
    const isEdit = plan !== null;

    editingPlanId = isEdit ? plan.PlanID : null;

    document.getElementById("plan-form-title").textContent =
        isEdit ? `Edit Plan #${plan.PlanID}` : "Add Plan";

    document.getElementById("plan-save-btn").textContent =
        isEdit ? "Save Changes" : "Add Plan";

    form.elements.PlanName.value = isEdit ? formatValue(plan.PlanName) : "";
    form.elements.PlanType.value = isEdit ? plan.PlanType : "Prepaid";
    form.elements.MonthlyPrice.value = isEdit ? plan.MonthlyPrice : "";
    form.elements.DataAllowanceGB.value = isEdit ? plan.DataAllowanceGB : "";
    form.elements.VoiceMinutes.value = isEdit ? plan.VoiceMinutes : "";
    form.elements.SMSCount.value = isEdit ? plan.SMSCount : "";

    clearFormErrors(form);
    document.getElementById("plan-dialog").showModal();
    form.elements.PlanName.focus();
}


async function savePlan(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const data = {
        PlanName: form.elements.PlanName.value.trim(),
        PlanType: form.elements.PlanType.value,
        MonthlyPrice: numberValue(form.elements.MonthlyPrice),
        DataAllowanceGB: numberValue(form.elements.DataAllowanceGB),
        VoiceMinutes: numberValue(form.elements.VoiceMinutes),
        SMSCount: numberValue(form.elements.SMSCount)
    };

    let ok = true;

    if (!data.PlanName) { setFieldError(form, "PlanName", "Required"); ok = false; }

    if (!(data.MonthlyPrice > 0)) { setFieldError(form, "MonthlyPrice", "Must be more than 0"); ok = false; }

    if (!(data.DataAllowanceGB >= 0)) { setFieldError(form, "DataAllowanceGB", "0 or more"); ok = false; }

    ["VoiceMinutes", "SMSCount"].forEach(name => {
        if (!(Number.isInteger(data[name]) && data[name] >= 0)) {
            setFieldError(form, name, "Whole number, 0 or more");
            ok = false;
        }
    });

    if (!ok) return;

    const isEdit = editingPlanId !== null;

    await runFormSave(form, document.getElementById("plan-save-btn"), async () => {

        if (isEdit) {
            await sendJSON("PUT", `/plans/${editingPlanId}`, data);
            showToast(`Plan #${editingPlanId} updated`);
        } else {
            const result = await sendJSON("POST", "/plans", data);
            showToast(`Plan #${result.PlanID} added`);
        }

        loadPlans();
    });
}


async function deletePlan(plan, button) {

    if (!confirm(`Delete plan #${plan.PlanID} (${formatValue(plan.PlanName)})?\n\nThis cannot be undone.`)) {
        return;
    }

    button.disabled = true;

    try {

        await sendJSON("DELETE", `/plans/${plan.PlanID}`);
        showToast(`Plan #${plan.PlanID} deleted`);
        loadPlans();

    } catch (error) {

        // e.g. "Plan cannot be deleted because 3 SIM card(s) use it"
        showToast(error.message, "error");
        button.disabled = false;
    }
}


/* =========================================================
   RECHARGES
   ---------------------------------------------------------
     POST /recharges -> new recharge (only for Active SIMs)
   Recharges are money records, so they are not edited or
   deleted from the dashboard.
========================================================= */

async function loadRecharges() {

    try {

        const recharges = await fetchAPI(endpointFor("/recharges", "/me/recharges"));

        console.log("Recharges:", recharges);

        renderTable("recharges-table", isAdmin() ? 6 : 5, recharges, "No recharge records found", r => [
            r.RechargeID,
            r.SIMNumber || `#${formatValue(r.SIMID)}`,
            adminCell(() => customerCell(r.CustomerName, r.CustomerID)),
            r.RechargeDate,
            formatCurrency(r.Amount),
            r.PaymentMode
        ]);

    } catch (error) {

        console.error("Recharge Error:", error);
        setTableMessage("recharges-table", isAdmin() ? 6 : 5, "Failed to load recharges: " + error.message, "error");
    }
}


async function openRechargeForm(presetSIMID = null) {

    const form = document.getElementById("recharge-form");
    const saveBtn = document.getElementById("recharge-save-btn");

    clearFormErrors(form);
    form.elements.Amount.value = "";
    form.elements.RechargeDate.value = todayISO();
    form.elements.PaymentMode.value = "UPI";
    form.elements.SIMID.replaceChildren(new Option("Loading SIM cards…", ""));
    saveBtn.disabled = true;

    document.getElementById("recharge-dialog").showModal();

    try {

        const [sims, plans] = await Promise.all([
            fetchAPI(endpointFor("/simcards", "/me/simcards")),
            fetchAPI("/plans")
        ]);

        // Plan price for each plan, to suggest the recharge amount
        const priceByPlan = {};
        plans.forEach(p => priceByPlan[p.PlanID] = p.MonthlyPrice);

        const activeSIMs = sims.filter(s => s.Status === "Active");

        fillSelect(
            form.elements.SIMID,
            activeSIMs,
            s => s.SIMID,
            s => isAdmin()
                ? `${formatValue(s.SIMNumber)} — ${formatValue(s.CustomerName)} (${formatValue(s.PlanName)})`
                : `${formatValue(s.SIMNumber)} (${formatValue(s.PlanName)})`,
            activeSIMs.length ? "Select a SIM card" : "No active SIM cards",
            presetSIMID ?? (activeSIMs.length === 1 ? activeSIMs[0].SIMID : "")
        );

        form.elements.SIMID.onchange = () => {
            const sim = activeSIMs.find(s => String(s.SIMID) === form.elements.SIMID.value);
            if (sim && priceByPlan[sim.PlanID] !== undefined) {
                form.elements.Amount.value = priceByPlan[sim.PlanID];
            }
        };

        form.elements.SIMID.onchange();
        saveBtn.disabled = activeSIMs.length === 0;
        form.elements.SIMID.focus();

    } catch (error) {

        showFormError(form, "Could not load SIM cards: " + error.message);
    }
}


async function saveRecharge(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const data = {
        SIMID: Number(form.elements.SIMID.value),
        Amount: numberValue(form.elements.Amount),
        RechargeDate: form.elements.RechargeDate.value,
        PaymentMode: form.elements.PaymentMode.value
    };

    let ok = true;

    if (!form.elements.SIMID.value) { setFieldError(form, "SIMID", "Choose a SIM card"); ok = false; }
    if (!(data.Amount > 0)) { setFieldError(form, "Amount", "Must be more than 0"); ok = false; }
    if (isAdmin() && !data.RechargeDate) { setFieldError(form, "RechargeDate", "Required"); ok = false; }

    if (!ok) return;

    // Customers always recharge with today's date (set by the server)
    if (isCustomer()) {
        delete data.RechargeDate;
    }

    await runFormSave(form, document.getElementById("recharge-save-btn"), async () => {
        const result = await sendJSON("POST", endpointFor("/recharges", "/me/recharges"), data);
        showToast(`Recharge #${result.RechargeID} of ${formatCurrency(data.Amount)} done`);
        reloadCurrentSection();
    });
}


/* =========================================================
   BILLS
   ---------------------------------------------------------
     POST /bills                 -> new bill (SQL Server adds 18% GST)
     POST /bills/update-overdue  -> Unpaid + past due date -> Overdue
   The "Pay" button opens the payment form for that bill.
========================================================= */

async function loadBills() {

    try {

        const bills = await fetchAPI(endpointFor("/bills", "/me/bills"));

        console.log("Bills:", bills);

        renderTable("bills-table", isAdmin() ? 10 : 9, bills, "No bills found", bill => [
            bill.BillID,
            adminCell(() => customerCell(bill.CustomerName, bill.CustomerID)),
            bill.SIMNumber || `#${formatValue(bill.SIMID)}`,
            bill.BillDate,
            bill.DueDate,
            formatCurrency(bill.TotalAmount),
            formatCurrency(bill.PaidAmount),
            formatCurrency(bill.Balance),
            badge(bill.Status),
            billActions(bill)
        ]);

    } catch (error) {

        console.error("Bill Error:", error);
        setTableMessage("bills-table", isAdmin() ? 10 : 9, "Failed to load bills: " + error.message, "error");
    }
}


// "Pay" button for bills that are not fully paid
function billActions(bill) {

    if (bill.Status === "Paid") {
        const done = document.createElement("span");
        done.className = "muted";
        done.textContent = "—";
        return done;
    }

    const payBtn = document.createElement("button");
    payBtn.type = "button";
    payBtn.className = "small-btn pay";
    payBtn.textContent = "Pay";
    payBtn.addEventListener("click", () => openPaymentForm(bill.BillID));

    return payBtn;
}


async function openBillForm() {

    const form = document.getElementById("bill-form");
    const saveBtn = document.getElementById("bill-save-btn");

    clearFormErrors(form);
    form.elements.BillDate.value = todayISO();
    form.elements.DueDate.value = addDaysISO(todayISO(), 15);
    form.elements.BaseAmount.value = "";
    updateBillPreview();

    form.elements.CustomerID.replaceChildren(new Option("Loading customers…", ""));
    form.elements.SIMID.replaceChildren(new Option("Choose a customer first", ""));
    saveBtn.disabled = true;

    document.getElementById("bill-dialog").showModal();

    try {

        const [customers, sims] = await Promise.all([
            fetchAPI("/customers"),
            fetchAPI("/simcards")
        ]);

        fillSelect(form.elements.CustomerID, customers, c => c.CustomerID, customerLabel, "Select a customer", "");

        // When the customer changes, show only that customer's SIM cards
        form.elements.CustomerID.onchange = () => {

            const customerId = Number(form.elements.CustomerID.value);
            const theirSIMs = sims.filter(s => s.CustomerID === customerId);

            fillSelect(
                form.elements.SIMID,
                theirSIMs,
                s => s.SIMID,
                s => `${formatValue(s.SIMNumber)} — ${formatValue(s.PlanName)} (${formatValue(s.Status)})`,
                !customerId ? "Choose a customer first"
                    : theirSIMs.length ? "Select a SIM card" : "This customer has no SIM cards",
                theirSIMs.length === 1 ? theirSIMs[0].SIMID : ""
            );
        };

        saveBtn.disabled = false;
        form.elements.CustomerID.focus();

    } catch (error) {

        showFormError(form, "Could not load customers: " + error.message);
    }
}


// Shows GST and total while typing (SQL Server stores the real values)
function updateBillPreview() {

    const form = document.getElementById("bill-form");
    const base = numberValue(form.elements.BaseAmount);
    const amount = base > 0 ? base : 0;

    document.getElementById("bill-preview").textContent =
        `GST (18%): ${formatCurrency(amount * 0.18)} · Total: ${formatCurrency(amount * 1.18)}`;
}


async function saveBill(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const data = {
        CustomerID: Number(form.elements.CustomerID.value),
        SIMID: Number(form.elements.SIMID.value),
        BillDate: form.elements.BillDate.value,
        DueDate: form.elements.DueDate.value,
        BaseAmount: numberValue(form.elements.BaseAmount),
        Status: "Unpaid"   // a new bill always starts unpaid
    };

    let ok = true;

    if (!form.elements.CustomerID.value) { setFieldError(form, "CustomerID", "Choose a customer"); ok = false; }
    if (!form.elements.SIMID.value) { setFieldError(form, "SIMID", "Choose a SIM card"); ok = false; }
    if (!data.BillDate) { setFieldError(form, "BillDate", "Required"); ok = false; }
    if (!data.DueDate) { setFieldError(form, "DueDate", "Required"); ok = false; }

    if (data.BillDate && data.DueDate && data.DueDate < data.BillDate) {
        setFieldError(form, "DueDate", "Cannot be before the bill date");
        ok = false;
    }

    if (!(data.BaseAmount > 0)) { setFieldError(form, "BaseAmount", "Must be more than 0"); ok = false; }

    if (!ok) return;

    await runFormSave(form, document.getElementById("bill-save-btn"), async () => {
        const result = await sendJSON("POST", "/bills", data);
        showToast(`Bill #${result.BillID} created — total ${formatCurrency(result.TotalAmount)}`);
        reloadCurrentSection();
    });
}


async function updateOverdueBills() {

    const button = document.getElementById("update-overdue-btn");
    button.disabled = true;

    try {

        const result = await sendJSON("POST", "/bills/update-overdue");
        const count = result.UpdatedBills ?? 0;

        showToast(count > 0
            ? `${count} bill(s) marked Overdue`
            : "No unpaid bills are past their due date");

        loadBills();

    } catch (error) {

        showToast(error.message, "error");

    } finally {

        button.disabled = false;
    }
}


/* =========================================================
   PAYMENTS
   ---------------------------------------------------------
     POST /payments -> record a payment against a bill.
   The API refuses more than the remaining balance and marks
   the bill Paid when the balance reaches zero.
========================================================= */

async function loadPayments() {

    try {

        const payments = await fetchAPI(endpointFor("/payments", "/me/payments"));

        console.log("Payments:", payments);

        renderTable("payments-table", isAdmin() ? 6 : 5, payments, "No payments found", p => [
            p.PaymentID,
            `Bill #${formatValue(p.BillID)}`,
            adminCell(() => customerCell(p.CustomerName, p.CustomerID)),
            p.PaymentDate,
            formatCurrency(p.Amount),
            p.PaymentMode
        ]);

    } catch (error) {

        console.error("Payment Error:", error);
        setTableMessage("payments-table", isAdmin() ? 6 : 5, "Failed to load payments: " + error.message, "error");
    }
}


// Remaining balance for each bill in the open payment form
let paymentBalances = {};


async function openPaymentForm(presetBillID = null) {

    const form = document.getElementById("payment-form");
    const saveBtn = document.getElementById("payment-save-btn");
    const note = document.getElementById("payment-balance-note");

    clearFormErrors(form);
    form.elements.Amount.value = "";
    form.elements.PaymentDate.value = todayISO();
    form.elements.PaymentMode.value = "UPI";
    form.elements.BillID.replaceChildren(new Option("Loading bills…", ""));
    note.textContent = "Choose a bill to see its remaining balance.";
    saveBtn.disabled = true;

    document.getElementById("payment-dialog").showModal();

    try {

        const bills = await fetchAPI(endpointFor("/bills", "/me/bills"));
        const unpaid = bills.filter(b => b.Status !== "Paid" && b.Balance > 0);

        paymentBalances = {};
        unpaid.forEach(b => paymentBalances[b.BillID] = b.Balance);

        fillSelect(
            form.elements.BillID,
            unpaid,
            b => b.BillID,
            b => `Bill #${b.BillID} — ${formatValue(b.CustomerName)} — balance ${formatCurrency(b.Balance)} (${b.Status})`,
            unpaid.length ? "Select a bill" : "No unpaid bills",
            presetBillID ?? ""
        );

        // When a bill is chosen, suggest paying the full balance
        form.elements.BillID.onchange = () => {

            const balance = paymentBalances[form.elements.BillID.value];

            if (balance !== undefined) {
                form.elements.Amount.value = balance;
                form.elements.Amount.max = balance;
                note.textContent = `Remaining balance: ${formatCurrency(balance)}. You can also pay part of it.`;
            } else {
                form.elements.Amount.value = "";
                note.textContent = "Choose a bill to see its remaining balance.";
            }
        };

        form.elements.BillID.onchange();
        saveBtn.disabled = unpaid.length === 0;
        (presetBillID ? form.elements.Amount : form.elements.BillID).focus();

    } catch (error) {

        showFormError(form, "Could not load bills: " + error.message);
    }
}


async function savePayment(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const billId = form.elements.BillID.value;
    const balance = paymentBalances[billId];

    const data = {
        BillID: Number(billId),
        Amount: numberValue(form.elements.Amount),
        PaymentDate: form.elements.PaymentDate.value,
        PaymentMode: form.elements.PaymentMode.value
    };

    let ok = true;

    if (!billId) { setFieldError(form, "BillID", "Choose a bill"); ok = false; }

    if (!(data.Amount > 0)) {
        setFieldError(form, "Amount", "Must be more than 0");
        ok = false;
    } else if (balance !== undefined && data.Amount > balance + 0.009) {
        setFieldError(form, "Amount", `Cannot be more than ${formatCurrency(balance)}`);
        ok = false;
    }

    if (isAdmin() && !data.PaymentDate) { setFieldError(form, "PaymentDate", "Required"); ok = false; }

    if (!ok) return;

    // Customers always pay with today's date (set by the server)
    if (isCustomer()) {
        delete data.PaymentDate;
    }

    await runFormSave(form, document.getElementById("payment-save-btn"), async () => {

        const result = await sendJSON("POST", endpointFor("/payments", "/me/payments"), data);

        showToast(result.BillStatus === "Paid"
            ? `Payment recorded — Bill #${data.BillID} is now fully paid`
            : `Payment recorded — ${formatCurrency(result.Balance)} still due on Bill #${data.BillID}`);

        reloadCurrentSection();
    });
}


/* =========================================================
   SUPPORT TICKETS
   ---------------------------------------------------------
     POST /supporttickets       -> new ticket
     PUT  /supporttickets/{id}  -> change status and priority
========================================================= */

let editingTicketId = null;


async function loadTickets() {

    try {

        const tickets = await fetchAPI(endpointFor("/supporttickets", "/me/supporttickets"));

        console.log("Support Tickets:", tickets);

        renderTable("tickets-table", isAdmin() ? 8 : 5, tickets, "No support tickets found", t => [
            t.TicketID,
            adminCell(() => customerCell(t.CustomerName, t.CustomerID)),
            ticketSubject(t),
            adminCell(() => aiCategoryCell(t)),
            t.TicketDate,
            badge(t.Status),
            badge(t.Priority),
            adminCell(() => ticketActions(t))
        ]);

    } catch (error) {

        console.error("Ticket Error:", error);
        setTableMessage("tickets-table", isAdmin() ? 8 : 5, "Failed to load support tickets: " + error.message, "error");
    }
}


// Subject, with the description shown when you hover over it
function ticketSubject(ticket) {
    const span = document.createElement("span");
    span.textContent = formatValue(ticket.Subject);
    span.title = formatValue(ticket.Description);
    return span;
}


function ticketActions(ticket) {

    const wrapper = document.createElement("div");
    wrapper.className = "row-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "small-btn";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openTicketForm(ticket));

    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "small-btn ai";
    aiBtn.textContent = "✨ AI Assist";
    aiBtn.addEventListener("click", () => openTicketAssistant(ticket));

    wrapper.append(editBtn, aiBtn);
    return wrapper;
}


async function openTicketForm(ticket = null) {

    const form = document.getElementById("ticket-form");
    const saveBtn = document.getElementById("ticket-save-btn");
    const isEdit = ticket !== null;

    editingTicketId = isEdit ? ticket.TicketID : null;

    document.getElementById("ticket-form-title").textContent =
        isEdit ? `Edit Ticket #${ticket.TicketID}` : "New Ticket";

    saveBtn.textContent = isEdit ? "Save Changes" : "Create Ticket";

    clearFormErrors(form);

    form.elements.Subject.value = isEdit ? formatValue(ticket.Subject) : "";
    form.elements.Description.value = isEdit ? formatValue(ticket.Description) : "";
    form.elements.TicketDate.value = isEdit ? formatValue(ticket.TicketDate).slice(0, 10) : todayISO();
    form.elements.Status.value = isEdit ? ticket.Status : "Open";
    form.elements.Priority.value = isEdit ? ticket.Priority : "Medium";

    // An existing ticket: only Status and Priority can change
    ["CustomerID", "Subject", "Description", "TicketDate"].forEach(name => {
        form.elements[name].disabled = isEdit;
    });
    document.getElementById("ticket-edit-note").hidden = !isEdit;

    document.getElementById("ticket-dialog").showModal();

    if (isEdit) {

        fillSelect(
            form.elements.CustomerID,
            [ticket],
            t => t.CustomerID,
            t => customerCell(t.CustomerName, t.CustomerID),
            "",
            ticket.CustomerID
        );

        saveBtn.disabled = false;
        form.elements.Status.focus();
        return;
    }

    // Customers raise tickets for themselves - no customer list needed
    if (isCustomer()) {
        saveBtn.disabled = false;
        form.elements.Subject.focus();
        return;
    }

    form.elements.CustomerID.replaceChildren(new Option("Loading customers…", ""));
    saveBtn.disabled = true;

    try {

        const customers = await fetchAPI("/customers");
        fillSelect(form.elements.CustomerID, customers, c => c.CustomerID, customerLabel, "Select a customer", "");

        saveBtn.disabled = false;
        form.elements.CustomerID.focus();

    } catch (error) {

        showFormError(form, "Could not load customers: " + error.message);
    }
}


async function saveTicket(event) {

    event.preventDefault();

    const form = event.target;
    const isEdit = editingTicketId !== null;

    clearFormErrors(form);

    const status = form.elements.Status.value;
    const priority = form.elements.Priority.value;

    if (isEdit) {

        await runFormSave(form, document.getElementById("ticket-save-btn"), async () => {
            await sendJSON("PUT", `/supporttickets/${editingTicketId}`, { Status: status, Priority: priority });
            showToast(`Ticket #${editingTicketId} updated`);
            loadTickets();
        });

        return;
    }

    if (isCustomer()) {

        const mine = {
            Subject: form.elements.Subject.value.trim(),
            Description: form.elements.Description.value.trim(),
            Priority: priority
        };

        if (!mine.Subject) {
            setFieldError(form, "Subject", "Required");
            return;
        }

        await runFormSave(form, document.getElementById("ticket-save-btn"), async () => {
            const result = await sendJSON("POST", "/me/supporttickets", mine);
            showToast(`Ticket #${result.TicketID} created — we will get back to you soon`);
            reloadCurrentSection();
        });

        return;
    }

    const data = {
        CustomerID: Number(form.elements.CustomerID.value),
        Subject: form.elements.Subject.value.trim(),
        Description: form.elements.Description.value.trim(),
        TicketDate: form.elements.TicketDate.value,
        Status: status,
        Priority: priority
    };

    let ok = true;

    if (!form.elements.CustomerID.value) { setFieldError(form, "CustomerID", "Choose a customer"); ok = false; }
    if (!data.Subject) { setFieldError(form, "Subject", "Required"); ok = false; }
    if (!data.TicketDate) { setFieldError(form, "TicketDate", "Required"); ok = false; }

    if (!ok) return;

    await runFormSave(form, document.getElementById("ticket-save-btn"), async () => {
        const result = await sendJSON("POST", "/supporttickets", data);
        showToast(`Ticket #${result.TicketID} created`);
        loadTickets();
    });
}


/* =========================================================
   LOGIN AND SESSIONS
   ---------------------------------------------------------
   - The token from /auth/login is kept in the browser
     (localStorage) so a page refresh keeps you logged in.
   - It is sent with every request (see fetchAPI).
   - Logging out, or an expired token, reloads the page so no
     data from the previous user stays on screen.
========================================================= */

// "login" or "setup" (setup = create the first administrator)
let authMode = "login";
let endingSession = false;

const LOGIN_MESSAGE_KEY = "tms_login_message";


// Browser storage can be blocked (private mode etc.) - never crash because of it
function storageGet(store, key) {
    try { return store.getItem(key); } catch (_) { return null; }
}

function storageSet(store, key, value) {
    try { store.setItem(key, value); } catch (_) { /* ignore */ }
}

function storageRemove(store, key) {
    try { store.removeItem(key); } catch (_) { /* ignore */ }
}


// Swaps texts marked with data-customer-text for customers
function applyRoleText() {

    document.querySelectorAll("[data-customer-text]").forEach(element => {

        if (element.dataset.adminText === undefined) {
            element.dataset.adminText = element.textContent;
        }

        element.textContent = isCustomer()
            ? element.dataset.customerText
            : element.dataset.adminText;
    });
}


// Message on the login card. type: "error" (red) or "info" (blue)
function showAuthMessage(message, type = "error") {

    const box = document.querySelector("#login-form .form-error");
    if (!box) return;

    box.textContent = message;
    box.classList.toggle("info", type === "info");
    box.hidden = false;
}


function setAuthMode(mode) {

    authMode = mode;
    const isSetup = mode === "setup";

    document.getElementById("auth-title").textContent =
        isSetup ? "Create the administrator account" : "Sign in";

    document.getElementById("auth-subtitle").textContent = isSetup
        ? "No accounts exist yet. Choose a username and password for the first administrator. Keep them safe."
        : "Enter your username and password.";

    document.getElementById("auth-confirm-field").hidden = !isSetup;
    document.getElementById("auth-submit-btn").textContent = isSetup ? "Create Account" : "Sign in";

    document.querySelector("#login-form [name=Password]").autocomplete =
        isSetup ? "new-password" : "current-password";
}


async function showLoginScreen(message = "", type = "error") {

    document.body.classList.add("logged-out");

    const form = document.getElementById("login-form");
    clearFormErrors(form);

    try {

        const status = await fetchAPI("/auth/status");
        setAuthMode(status.needsSetup ? "setup" : "login");

        if (message) {
            showAuthMessage(message, type);
        }

    } catch (error) {

        setAuthMode("login");
        showAuthMessage(error.message, "error");
    }

    form.elements.Username.focus();
}


// Called after a successful login, or when a saved token is still valid
async function startSession() {

    const me = await fetchAPI("/auth/me");

    currentUser = me;

    document.body.classList.remove("logged-out", "role-admin", "role-customer");
    document.body.classList.add(isAdmin() ? "role-admin" : "role-customer");

    document.getElementById("user-name").textContent = me.Username;

    const roleBadge = document.getElementById("user-role");
    roleBadge.textContent = me.Role;
    roleBadge.className = "badge " + badgeColour(me.Role);

    document.getElementById("welcome-text").textContent = isCustomer()
        ? `Welcome, ${me.CustomerName || me.Username}`
        : `Welcome, ${me.Username} — administrator`;

    applyRoleText();

    showSection(location.hash.slice(1) || homeSection());
}


// On page load: continue the previous session if its token still works
async function restoreSession() {

    const message = storageGet(sessionStorage, LOGIN_MESSAGE_KEY);
    storageRemove(sessionStorage, LOGIN_MESSAGE_KEY);

    const savedToken = storageGet(localStorage, TOKEN_STORAGE_KEY);

    if (!savedToken) {
        showLoginScreen(message || "", "info");
        return;
    }

    authToken = savedToken;

    try {

        await startSession();

    } catch (error) {

        if (error.status === 401) {
            // endSession() already reloads the page with a message
            return;
        }

        // API offline: keep the token and try again when it comes back
        authToken = null;
        currentUser = null;
        showLoginScreen(error.message, "error");
    }
}


async function submitLoginForm(event) {

    event.preventDefault();

    const form = event.target;
    const button = document.getElementById("auth-submit-btn");
    const isSetup = authMode === "setup";

    clearFormErrors(form);

    const username = form.elements.Username.value.trim();
    const password = form.elements.Password.value;

    let ok = true;

    if (!username) { setFieldError(form, "Username", "Required"); ok = false; }
    if (!password) { setFieldError(form, "Password", "Required"); ok = false; }

    if (isSetup) {

        if (username && !/^[A-Za-z0-9._-]{3,50}$/.test(username)) {
            setFieldError(form, "Username", "3–50 letters, numbers, dot, dash or underscore");
            ok = false;
        }

        if (password && password.length < 8) {
            setFieldError(form, "Password", "At least 8 characters");
            ok = false;
        }

        if (form.elements.ConfirmPassword.value !== password) {
            setFieldError(form, "ConfirmPassword", "Passwords do not match");
            ok = false;
        }
    }

    if (!ok) return;

    const idleText = button.textContent;
    button.disabled = true;
    button.textContent = isSetup ? "Creating…" : "Signing in…";

    try {

        const result = await sendJSON("POST", isSetup ? "/auth/setup" : "/auth/login", {
            Username: username,
            Password: password
        });

        authToken = result.token;
        storageSet(localStorage, TOKEN_STORAGE_KEY, result.token);

        form.reset();
        await startSession();

        showToast(isSetup
            ? "Administrator account created — welcome!"
            : `Welcome, ${currentUser.Username}`);

    } catch (error) {

        authToken = null;
        currentUser = null;
        storageRemove(localStorage, TOKEN_STORAGE_KEY);

        if (isSetup && error.status === 409) {
            // Someone already created the admin - switch to normal login
            showLoginScreen(error.message, "info");
        } else {
            showAuthMessage(error.message, "error");
        }

    } finally {

        button.disabled = false;
        button.textContent = idleText;
    }
}


// Logs out and reloads the page (clears everything from the screen)
function endSession(message = "") {

    if (endingSession) return;
    endingSession = true;

    storageRemove(localStorage, TOKEN_STORAGE_KEY);

    if (message) {
        storageSet(sessionStorage, LOGIN_MESSAGE_KEY, message);
    }

    authToken = null;
    currentUser = null;

    history.replaceState(null, "", location.pathname);
    location.reload();
}


function logout() {
    endSession("You have logged out.");
}


// Customer's SIM table: "Recharge" button for active SIMs
function rechargeButton(sim) {

    if (sim.Status !== "Active") {
        const none = document.createElement("span");
        none.className = "muted";
        none.textContent = "—";
        return none;
    }

    const button = document.createElement("button");
    button.type = "button";
    button.className = "small-btn pay";
    button.textContent = "Recharge";
    button.addEventListener("click", () => openRechargeForm(sim.SIMID));
    return button;
}


/* =========================================================
   CHANGE MY PASSWORD / RESET SOMEONE'S PASSWORD (admin)
========================================================= */

// null = my own password, otherwise the user being reset
let passwordTarget = null;


function openPasswordForm(user = null) {

    const form = document.getElementById("password-form");

    passwordTarget = user;
    form.reset();
    clearFormErrors(form);

    document.getElementById("password-form-title").textContent =
        user ? `Reset Password — ${user.Username}` : "Change My Password";

    document.getElementById("current-password-field").hidden = user !== null;

    document.getElementById("password-dialog").showModal();
    (user ? form.elements.NewPassword : form.elements.CurrentPassword).focus();
}


async function savePassword(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const current = form.elements.CurrentPassword.value;
    const next = form.elements.NewPassword.value;

    let ok = true;

    if (!passwordTarget && !current) { setFieldError(form, "CurrentPassword", "Required"); ok = false; }
    if (next.length < 8) { setFieldError(form, "NewPassword", "At least 8 characters"); ok = false; }

    if (form.elements.ConfirmPassword.value !== next) {
        setFieldError(form, "ConfirmPassword", "Passwords do not match");
        ok = false;
    }

    if (!ok) return;

    const target = passwordTarget;

    await runFormSave(form, document.getElementById("password-save-btn"), async () => {

        if (target) {
            await sendJSON("PUT", `/users/${target.UserID}/password`, { NewPassword: next });
            showToast(`Password reset for ${target.Username}. Give it to them privately.`);
        } else {
            await sendJSON("POST", "/auth/change-password", { CurrentPassword: current, NewPassword: next });
            showToast("Your password has been changed");
        }
    });
}


/* =========================================================
   USERS & LOGINS (admin)
   ---------------------------------------------------------
     GET    /users                 -> list
     POST   /users                 -> add admin or customer login
     PUT    /users/{id}/password   -> reset password
     DELETE /users/{id}            -> delete (not yourself, not the last admin)
========================================================= */

async function loadUsers() {

    try {

        const users = await fetchAPI("/users");

        renderTable("users-table", 6, users, "No users found", u => [
            u.UserID,
            u.UserID === currentUser.UserID ? `${u.Username} (you)` : u.Username,
            badge(u.Role),
            u.CustomerID ? customerCell(u.CustomerName, u.CustomerID) : "—",
            u.CreatedAt,
            userActions(u)
        ]);

    } catch (error) {

        console.error("Users Error:", error);
        setTableMessage("users-table", 6, "Failed to load users: " + error.message, "error");
    }
}


function userActions(user) {

    const wrapper = document.createElement("div");
    wrapper.className = "row-actions";

    const resetBtn = document.createElement("button");
    resetBtn.type = "button";
    resetBtn.className = "small-btn";
    resetBtn.textContent = "Reset Password";
    resetBtn.addEventListener("click", () => openPasswordForm(user));
    wrapper.appendChild(resetBtn);

    if (user.UserID !== currentUser.UserID) {

        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "small-btn danger";
        deleteBtn.textContent = "Delete";
        deleteBtn.addEventListener("click", () => deleteUser(user, deleteBtn));
        wrapper.appendChild(deleteBtn);
    }

    return wrapper;
}


async function deleteUser(user, button) {

    if (!confirm(`Delete the login "${user.Username}"?\n\nThey will be logged out immediately. Customer data is NOT deleted.`)) {
        return;
    }

    button.disabled = true;

    try {

        await sendJSON("DELETE", `/users/${user.UserID}`);
        showToast(`Login "${user.Username}" deleted`);
        loadUsers();

    } catch (error) {

        showToast(error.message, "error");
        button.disabled = false;
    }
}


function updateUserFormRole() {
    const form = document.getElementById("user-form");
    document.getElementById("user-customer-field").hidden = form.elements.Role.value !== "Customer";
}


async function openUserForm() {

    const form = document.getElementById("user-form");
    const saveBtn = document.getElementById("user-save-btn");

    form.reset();
    clearFormErrors(form);
    form.elements.Role.value = "Customer";
    updateUserFormRole();

    form.elements.CustomerID.replaceChildren(new Option("Loading customers…", ""));
    saveBtn.disabled = true;

    document.getElementById("user-dialog").showModal();
    form.elements.Username.focus();

    try {

        const [customers, users] = await Promise.all([
            fetchAPI("/customers"),
            fetchAPI("/users")
        ]);

        // Each customer can have only one login
        const hasLogin = new Set(users.filter(u => u.CustomerID).map(u => u.CustomerID));
        const available = customers.filter(c => !hasLogin.has(c.CustomerID));

        fillSelect(
            form.elements.CustomerID,
            available,
            c => c.CustomerID,
            customerLabel,
            available.length ? "Select a customer" : "Every customer already has a login",
            ""
        );

        saveBtn.disabled = false;

    } catch (error) {

        showFormError(form, "Could not load customers: " + error.message);
    }
}


async function saveUser(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const role = form.elements.Role.value;

    const data = {
        Username: form.elements.Username.value.trim(),
        Password: form.elements.Password.value,
        Role: role,
        CustomerID: role === "Customer" && form.elements.CustomerID.value
            ? Number(form.elements.CustomerID.value)
            : null
    };

    let ok = true;

    if (!/^[A-Za-z0-9._-]{3,50}$/.test(data.Username)) {
        setFieldError(form, "Username", "3–50 letters, numbers, dot, dash or underscore");
        ok = false;
    }

    if (role === "Customer" && !data.CustomerID) {
        setFieldError(form, "CustomerID", "Choose a customer");
        ok = false;
    }

    if (data.Password.length < 8) { setFieldError(form, "Password", "At least 8 characters"); ok = false; }

    if (form.elements.ConfirmPassword.value !== data.Password) {
        setFieldError(form, "ConfirmPassword", "Passwords do not match");
        ok = false;
    }

    if (!ok) return;

    await runFormSave(form, document.getElementById("user-save-btn"), async () => {
        const result = await sendJSON("POST", "/users", data);
        showToast(`Login "${result.Username}" created (${role})`);
        loadUsers();
    });
}


/* =========================================================
   DATA USAGE
   ---------------------------------------------------------
     Admin:    GET /usage/summary, GET /usage, POST /usage,
               DELETE /usage/{id}, POST/DELETE /usage/demo
     Customer: GET /me/usage (only their own SIM cards)
========================================================= */

function formatGB(gb) {
    return Number(gb ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 2 }) + " GB";
}


function formatNumber(n) {
    return Number(n ?? 0).toLocaleString("en-IN");
}


// "0.38 / 1.5 GB" with a thin bar showing how much of the plan is used
function usageMeter(usedText, allowanceText, pct) {

    const wrapper = document.createElement("div");
    wrapper.className = "meter-cell";

    const label = document.createElement("span");
    label.textContent = allowanceText ? `${usedText} / ${allowanceText}` : usedText;
    wrapper.appendChild(label);

    if (pct !== null && pct !== undefined) {

        const bar = document.createElement("div");
        bar.className = "meter" + (pct > 100 ? " over" : "");
        bar.title = `${pct}% of the plan`;

        const fill = document.createElement("span");
        fill.style.width = Math.min(pct, 100) + "%";
        bar.appendChild(fill);

        const pctText = document.createElement("small");
        pctText.className = "muted";
        pctText.textContent = pct > 100 ? `${pct}% — over the plan` : `${pct}%`;

        wrapper.append(bar, pctText);
    }

    return wrapper;
}


// "▼ 75%" / "▲ 20%" compared with the 30 days before
function changeText(pct) {
    if (pct === null || pct === undefined) return "—";
    if (pct === 0) return "No change";
    return (pct < 0 ? "▼ " : "▲ ") + Math.abs(pct) + "%";
}


// Rounds the chart's top value up to a clean number (1, 2, 2.5, 5 × 10ⁿ)
function niceMax(value) {

    if (!(value > 0)) return 1;

    const exp = Math.pow(10, Math.floor(Math.log10(value)));
    const f = value / exp;
    const step = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;

    return step * exp;
}


function shortDate(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}


/*
   Column chart of daily data use (one series, so no legend: the
   panel title names it). Hover or keyboard-focus a day to see its values.
*/
function renderUsageChart(daily) {

    const chart = document.getElementById("usage-chart");
    chart.replaceChildren();

    const max = Math.max(0, ...daily.map(d => d.DataGB));

    if (max === 0) {
        const empty = document.createElement("p");
        empty.className = "chart-empty";
        empty.textContent = isAdmin()
            ? "No usage recorded in the last 30 days. Record usage, or click “Generate sample data” to try the page."
            : "No usage recorded for your SIM cards in the last 30 days.";
        chart.appendChild(empty);
        return;
    }

    const top = niceMax(max);
    const peakIndex = daily.findIndex(d => d.DataGB === max);
    const tickText = v => Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 });

    // Y axis labels and hairline gridlines at 0, half and top
    const axis = document.createElement("div");
    axis.className = "chart-axis";

    const plot = document.createElement("div");
    plot.className = "chart-plot";

    [0, 0.5, 1].forEach(f => {
        const tick = document.createElement("span");
        tick.style.bottom = f * 100 + "%";
        tick.textContent = tickText(top * f);
        axis.appendChild(tick);

        const line = document.createElement("div");
        line.className = "chart-gridline";
        line.style.bottom = f * 100 + "%";
        plot.appendChild(line);
    });

    const bars = document.createElement("div");
    bars.className = "chart-bars";

    const labels = document.createElement("div");
    labels.className = "chart-xlabels";

    const tooltip = document.createElement("div");
    tooltip.className = "chart-tooltip";
    tooltip.hidden = true;

    const showTip = (slot, d) => {
        tooltip.replaceChildren();
        const title = document.createElement("strong");
        title.textContent = shortDate(d.Date);
        const value = document.createElement("span");
        value.textContent = `${formatGB(d.DataGB)} · ${formatNumber(d.Minutes)} min`;
        tooltip.append(title, value);
        tooltip.hidden = false;

        const chartBox = chart.getBoundingClientRect();
        const slotBox = slot.getBoundingClientRect();
        const left = slotBox.left - chartBox.left + slotBox.width / 2;
        tooltip.style.left = Math.min(Math.max(left, 60), chartBox.width - 60) + "px";
    };

    daily.forEach((d, i) => {

        const pct = d.DataGB / top * 100;

        const slot = document.createElement("div");
        slot.className = "chart-slot";
        slot.tabIndex = 0;
        slot.setAttribute("aria-label", `${shortDate(d.Date)}: ${formatGB(d.DataGB)}, ${d.Minutes} minutes`);

        const bar = document.createElement("div");
        bar.className = "chart-bar";
        bar.style.height = d.DataGB > 0 ? `max(${pct}%, 2px)` : "0";
        slot.appendChild(bar);

        // Label only the busiest day; the axis and tooltip carry the rest
        if (i === peakIndex) {
            const peak = document.createElement("span");
            peak.className = "chart-peak";
            peak.style.bottom = `calc(${pct}% + 4px)`;
            peak.textContent = tickText(d.DataGB);
            slot.appendChild(peak);
        }

        slot.addEventListener("mouseenter", () => showTip(slot, d));
        slot.addEventListener("focus", () => showTip(slot, d));
        slot.addEventListener("mouseleave", () => { tooltip.hidden = true; });
        slot.addEventListener("blur", () => { tooltip.hidden = true; });

        bars.appendChild(slot);

        // A date under every 5th day (every 10th on phones) and under today
        const label = document.createElement("span");
        const last = i === daily.length - 1;
        if (i % 5 === 0 && i < daily.length - 3) {
            label.textContent = shortDate(d.Date);
            if (i % 10 !== 0) label.className = "minor";
        } else if (last) {
            label.textContent = shortDate(d.Date);
            label.className = "last";
        }
        labels.appendChild(label);
    });

    plot.appendChild(bars);

    const spacer = document.createElement("div");
    chart.append(axis, plot, spacer, labels, tooltip);
}


async function loadUsage() {

    const alertBox = document.getElementById("usage-alert");
    const demoNote = document.getElementById("usage-demo-note");
    const removeBtn = document.getElementById("remove-demo-usage-btn");
    const setText = (id, value) => { document.getElementById(id).textContent = value; };

    try {

        const days = Number(document.getElementById("usage-records-days").value) || 7;

        let [summary, records] = isAdmin()
            ? await Promise.all([fetchAPI("/usage/summary"), fetchAPI(`/usage?days=${days}`)])
            : await fetchAPI("/me/usage").then(data => [data, data.records]);

        // Customers get the last 30 days; show the chosen period
        if (isCustomer()) {
            const since = addDaysISO(todayISO(), -(days - 1));
            records = records.filter(r => r.UsageDate >= since);
        }

        const sims = summary.sims;
        const withData = sims.filter(s => s.HasData);

        setText("usage-total-data", formatGB(sims.reduce((sum, s) => sum + s.DataUsedGB, 0)));
        setText("usage-total-minutes", formatNumber(sims.reduce((sum, s) => sum + s.VoiceUsed, 0)));
        setText("usage-total-sms", formatNumber(sims.reduce((sum, s) => sum + s.SMSUsed, 0)));
        setText("usage-sims-with-data", `${withData.length} of ${sims.length}`);

        const demoCount = isAdmin() ? summary.totals.DemoRecords : 0;
        demoNote.hidden = demoCount === 0;
        demoNote.textContent = `Showing ${formatNumber(demoCount)} sample (generated) usage records. ` +
            "Click “Remove sample data” before you start recording real usage.";
        removeBtn.hidden = demoCount === 0;

        document.getElementById("usage-chart-note").textContent =
            `${shortDate(summary.daily[0].Date)} – ${shortDate(summary.daily[summary.daily.length - 1].Date)}`;
        renderUsageChart(summary.daily);

        renderTable("usage-sims-table", isAdmin() ? 9 : 8, sims, "No SIM cards found", s => [
            s.SIMNumber,
            adminCell(() => customerCell(s.CustomerName, s.CustomerID)),
            `${formatValue(s.PlanName)} (${formatValue(s.PlanType)})`,
            badge(s.Status),
            s.HasData ? usageMeter(formatValue(s.DataUsedGB), formatGB(s.DataAllowanceGB), s.DataPct) : "No usage recorded",
            s.HasData ? usageMeter(formatNumber(s.VoiceUsed), formatNumber(s.VoiceAllowance), s.VoicePct) : "—",
            s.HasData ? usageMeter(formatNumber(s.SMSUsed), formatNumber(s.SMSAllowance), s.SMSPct) : "—",
            s.HasData ? changeText(s.DataChangePct) : "—",
            s.LastUsageDate || "—"
        ]);

        renderTable("usage-records-table", isAdmin() ? 8 : 5, records,
            `No usage records in the last ${days} days`,
            r => [
                r.UsageDate,
                r.SIMNumber || `#${formatValue(r.SIMID)}`,
                adminCell(() => customerCell(r.CustomerName, r.CustomerID)),
                r.DataUsedMB >= 1024 ? formatGB(r.DataUsedGB) : `${formatNumber(r.DataUsedMB)} MB`,
                formatNumber(r.VoiceMinutes),
                formatNumber(r.SMSCount),
                adminCell(() => ({ badge: r.Source === "Demo" ? "Sample" : r.Source })),
                adminCell(() => usageDeleteButton(r))
            ]);

        alertBox.hidden = true;

    } catch (error) {

        console.error("Usage Error:", error);

        alertBox.textContent = "Could not load usage: " + error.message;
        alertBox.hidden = false;
        setTableMessage("usage-sims-table", isAdmin() ? 9 : 8, "Failed to load usage: " + error.message, "error");
        setTableMessage("usage-records-table", isAdmin() ? 8 : 5, "Failed to load usage: " + error.message, "error");
    }
}


function usageDeleteButton(record) {

    const button = document.createElement("button");
    button.type = "button";
    button.className = "small-btn danger";
    button.textContent = "Delete";

    button.addEventListener("click", async () => {

        if (!confirm(`Delete the usage record for ${record.SIMNumber} on ${record.UsageDate}?`)) return;

        button.disabled = true;

        try {
            await sendJSON("DELETE", `/usage/${record.UsageID}`);
            showToast("Usage record deleted");
            loadUsage();
        } catch (error) {
            showToast(error.message, "error");
            button.disabled = false;
        }
    });

    return button;
}


async function openUsageForm() {

    const form = document.getElementById("usage-form");
    const saveBtn = document.getElementById("usage-save-btn");

    clearFormErrors(form);
    form.elements.UsageDate.value = todayISO();
    form.elements.UsageDate.max = todayISO();
    form.elements.DataUsedMB.value = "0";
    form.elements.VoiceMinutes.value = "0";
    form.elements.SMSCount.value = "0";
    form.elements.SIMID.replaceChildren(new Option("Loading SIM cards…", ""));
    saveBtn.disabled = true;

    document.getElementById("usage-dialog").showModal();

    try {

        const sims = await fetchAPI("/simcards");

        fillSelect(
            form.elements.SIMID,
            sims,
            s => s.SIMID,
            s => `${formatValue(s.SIMNumber)} — ${formatValue(s.CustomerName)} (${formatValue(s.PlanName)}, ${formatValue(s.Status)})`,
            sims.length ? "Select a SIM card" : "No SIM cards yet",
            ""
        );

        saveBtn.disabled = sims.length === 0;
        form.elements.SIMID.focus();

    } catch (error) {

        showFormError(form, "Could not load SIM cards: " + error.message);
    }
}


async function saveUsage(event) {

    event.preventDefault();

    const form = event.target;
    clearFormErrors(form);

    const data = {
        SIMID: Number(form.elements.SIMID.value),
        UsageDate: form.elements.UsageDate.value,
        DataUsedMB: numberValue(form.elements.DataUsedMB),
        VoiceMinutes: numberValue(form.elements.VoiceMinutes),
        SMSCount: numberValue(form.elements.SMSCount)
    };

    let ok = true;

    if (!form.elements.SIMID.value) { setFieldError(form, "SIMID", "Choose a SIM card"); ok = false; }
    if (!data.UsageDate) { setFieldError(form, "UsageDate", "Required"); ok = false; }
    else if (data.UsageDate > todayISO()) { setFieldError(form, "UsageDate", "Cannot be in the future"); ok = false; }
    if (!(data.DataUsedMB >= 0)) { setFieldError(form, "DataUsedMB", "0 or more"); ok = false; }
    if (!(Number.isInteger(data.VoiceMinutes) && data.VoiceMinutes >= 0 && data.VoiceMinutes <= 1440)) {
        setFieldError(form, "VoiceMinutes", "Whole number, 0–1440"); ok = false;
    }
    if (!(Number.isInteger(data.SMSCount) && data.SMSCount >= 0 && data.SMSCount <= 1000)) {
        setFieldError(form, "SMSCount", "Whole number, 0–1000"); ok = false;
    }

    if (!ok) return;

    await runFormSave(form, document.getElementById("usage-save-btn"), async () => {
        await sendJSON("POST", "/usage", data);
        showToast(`Usage for ${data.UsageDate} saved`);
        loadUsage();
    });
}


async function generateDemoUsage(event) {

    const ok = confirm(
        "Add sample usage for every SIM card for the last 60 days?\n\n" +
        "The records are marked as samples and can be removed with “Remove sample data”. " +
        "Days that already have usage are not changed."
    );

    if (!ok) return;

    const button = event.currentTarget;
    button.disabled = true;

    try {
        const result = await sendJSON("POST", "/usage/demo");
        showToast(result.message);
        loadUsage();
    } catch (error) {
        showToast(error.message, "error");
    } finally {
        button.disabled = false;
    }
}


async function removeDemoUsage(event) {

    if (!confirm("Delete all sample (generated) usage records? Usage you recorded yourself is kept.")) return;

    const button = event.currentTarget;
    button.disabled = true;

    try {
        const result = await sendJSON("DELETE", "/usage/demo");
        showToast(result.message);
        loadUsage();
    } catch (error) {
        showToast(error.message, "error");
    } finally {
        button.disabled = false;
    }
}


/* =========================================================
   CHURN RISK (admin)
   ---------------------------------------------------------
     GET /churn-risk -> every customer's score, reasons and
                        suggested actions (rule-based, see
                        backend/ai/churn_risk.py)
========================================================= */

let churnReport = null;
let churnLevel = "";


function bulletList(items, className) {
    const list = document.createElement("ul");
    list.className = className;
    items.forEach(build => {
        const li = document.createElement("li");
        build(li);
        list.appendChild(li);
    });
    return list;
}


function churnCustomerCell(c) {

    const wrapper = document.createElement("div");
    wrapper.className = "churn-customer";

    const name = document.createElement("strong");
    name.textContent = `${c.CustomerName} (#${c.CustomerID})`;

    const details = document.createElement("small");
    details.className = "muted";

    const parts = [c.City, `${c.ActiveSIMs}/${c.SIMs} SIM active`];
    if (c.DataLast30GB !== null) parts.push(`${formatGB(c.DataLast30GB)} in 30 days`);
    if (c.DataChangePct !== null) parts.push(changeText(c.DataChangePct));
    details.textContent = parts.filter(Boolean).join(" · ");

    wrapper.append(name, details);
    return wrapper;
}


function churnRiskCell(c) {

    const wrapper = document.createElement("div");
    wrapper.className = "risk-cell";

    const top = document.createElement("div");
    top.className = "risk-top";

    const level = document.createElement("span");
    level.className = "badge " + badgeColour(c.Level);
    level.textContent = c.Level;

    const score = document.createElement("strong");
    score.textContent = c.Score;

    const outOf = document.createElement("small");
    outOf.className = "muted";
    outOf.textContent = "/100";

    top.append(level, score, outOf);

    const bar = document.createElement("div");
    bar.className = "meter risk-" + c.Level.toLowerCase();
    const fill = document.createElement("span");
    fill.style.width = c.Score + "%";
    bar.appendChild(fill);

    wrapper.append(top, bar);
    return wrapper;
}


function renderChurnTable() {

    if (!churnReport) return;

    const rows = churnReport.customers.filter(c => !churnLevel || c.Level === churnLevel);

    renderTable("churn-table", 4, rows,
        churnLevel ? `No ${churnLevel.toLowerCase()}-risk customers` : "No customers with SIM cards to score yet",
        c => [
            churnCustomerCell(c),
            churnRiskCell(c),
            c.Reasons.length
                ? bulletList(c.Reasons.map(r => li => {
                    const pts = document.createElement("span");
                    pts.className = "points";
                    pts.textContent = "+" + r.points;
                    li.append(pts, " " + r.text);
                }), "reason-list")
                : "No warning signs",
            bulletList(c.Actions.map(a => li => { li.textContent = a; }), "action-list")
        ]);
}


async function loadChurn() {

    const alertBox = document.getElementById("churn-alert");
    const usageNote = document.getElementById("churn-usage-note");

    try {

        churnReport = await fetchAPI("/churn-risk");

        const s = churnReport.summary;
        document.getElementById("churn-high").textContent = s.High;
        document.getElementById("churn-medium").textContent = s.Medium;
        document.getElementById("churn-low").textContent = s.Low;
        document.getElementById("churn-not-scored").textContent = s.NotScored;

        usageNote.hidden = churnReport.usageDataAvailable;
        usageNote.textContent = "No usage is recorded yet, so the usage warning signs (falling use, silent SIM, " +
            "low use of the plan) are not counted. Add usage on the Data Usage page.";

        renderTable("churn-rules", 2, churnReport.rules, "—", r => [r.signal, "+" + r.points]);
        renderChurnTable();

        alertBox.hidden = true;

    } catch (error) {

        console.error("Churn Error:", error);

        alertBox.textContent = "Could not load churn risk: " + error.message;
        alertBox.hidden = false;
        setTableMessage("churn-table", 4, "Failed to load churn risk: " + error.message, "error");
    }
}


function setChurnFilter(level) {

    churnLevel = level;

    document.querySelectorAll("#churn-filter .chip").forEach(chip => {
        chip.classList.toggle("active", chip.dataset.level === level);
    });

    renderChurnTable();
}


/* =========================================================
   MY ACCOUNT (customer home page)
========================================================= */

async function loadAccount() {

    const alertBox = document.getElementById("account-alert");
    const setText = (id, value) => { document.getElementById(id).textContent = formatValue(value); };

    try {

        const [profile, sims, bills, recharges, tickets] = await Promise.all([
            fetchAPI("/me/profile"),
            fetchAPI("/me/simcards"),
            fetchAPI("/me/bills"),
            fetchAPI("/me/recharges"),
            fetchAPI("/me/supporttickets")
        ]);

        setText("acc-name", `${formatValue(profile.FirstName)} ${formatValue(profile.LastName)}`.trim());
        setText("acc-phone", profile.Phone);
        setText("acc-email", profile.Email);
        setText("acc-city", profile.City);
        setText("acc-since", profile.RegistrationDate);

        const unpaid = bills.filter(b => b.Status !== "Paid" && b.Balance > 0);

        setText("acc-active-sims", sims.filter(s => s.Status === "Active").length);
        setText("acc-amount-due", formatCurrency(unpaid.reduce((sum, b) => sum + b.Balance, 0)));
        setText("acc-total-recharged", formatCurrency(recharges.reduce((sum, r) => sum + r.Amount, 0)));
        setText("acc-open-tickets", tickets.filter(t => t.Status === "Open" || t.Status === "In Progress").length);

        renderTable("account-bills", 5, unpaid, "Nothing to pay — you're all caught up", b => [
            `Bill #${b.BillID}`,
            b.DueDate,
            formatCurrency(b.Balance),
            badge(b.Status),
            billActions(b)
        ]);

        alertBox.hidden = true;

    } catch (error) {

        console.error("Account Error:", error);

        alertBox.textContent = "Could not load your account: " + error.message;
        alertBox.hidden = false;
        setTableMessage("account-bills", 5, "Failed to load bills: " + error.message, "error");
    }
}


/* =========================================================
   AI ASSISTANT PAGE
   ---------------------------------------------------------
     GET  /ai/status           -> is AI installed? example questions
     POST /ai/ask              -> answer a question (read-only)
     POST /ai/recommend-plans  -> rank plans for the given needs
========================================================= */

let aiStatusLoaded = false;


async function loadAssistant() {

    const warning = document.getElementById("ai-unavailable");

    try {

        const status = await fetchAPI("/ai/status");

        if (!status.available) {
            warning.textContent = "The question assistant is switched off: " + status.message +
                " The Plan Recommender still works.";
            warning.hidden = false;
            renderSuggestions([]);
            return;
        }

        warning.hidden = true;

        if (!aiStatusLoaded) {
            renderSuggestions(status.suggestions || []);
            aiStatusLoaded = true;
        }

    } catch (error) {

        warning.textContent = "Could not reach the AI assistant: " + error.message;
        warning.hidden = false;
    }

    document.querySelector("#chat-form [name=Question]")?.focus();
}


function renderSuggestions(questions) {

    const row = document.getElementById("chat-suggestions");

    const chips = questions.map(question => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip";
        chip.textContent = question;
        chip.addEventListener("click", () => askQuestion(question));
        return chip;
    });

    row.replaceChildren(...chips);
}


// A small table built safely with textContent (used in chat answers)
function buildTable(columns, rows) {

    const wrapper = document.createElement("div");
    wrapper.className = "table-container";

    const tableEl = document.createElement("table");
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");

    columns.forEach(name => {
        const th = document.createElement("th");
        th.textContent = name;
        headRow.appendChild(th);
    });

    head.appendChild(headRow);

    const body = document.createElement("tbody");

    rows.forEach(values => {
        const tr = document.createElement("tr");
        values.forEach(value => {
            const td = document.createElement("td");
            td.textContent = formatValue(value);
            tr.appendChild(td);
        });
        body.appendChild(tr);
    });

    tableEl.append(head, body);
    wrapper.appendChild(tableEl);
    return wrapper;
}


function addChatMessage(who, build) {

    const log = document.getElementById("chat-log");

    const message = document.createElement("div");
    message.className = `chat-message ${who}`;

    const bubble = document.createElement("div");
    bubble.className = "chat-bubble";
    build(bubble);

    message.appendChild(bubble);
    log.appendChild(message);
    log.scrollTop = log.scrollHeight;

    return bubble;
}


async function askQuestion(question) {

    question = (question || "").trim();
    if (!question) return;

    const input = document.querySelector("#chat-form [name=Question]");
    const sendBtn = document.getElementById("chat-send-btn");

    input.value = "";
    sendBtn.disabled = true;

    addChatMessage("user", bubble => { bubble.textContent = question; });

    const pending = addChatMessage("bot", bubble => { bubble.textContent = "Thinking…"; });

    try {

        const reply = await sendJSON("POST", "/ai/ask", { Question: question });

        pending.replaceChildren();

        const title = document.createElement("strong");
        title.textContent = reply.title;

        const text = document.createElement("p");
        text.textContent = reply.answer;

        pending.append(title, text);

        if (reply.table && reply.table.rows && reply.table.rows.length) {
            pending.appendChild(buildTable(reply.table.columns, reply.table.rows));
        }

        if (reply.suggestions && reply.suggestions.length) {
            const chips = document.createElement("div");
            chips.className = "chip-row";
            chips.style.marginTop = "10px";
            reply.suggestions.forEach(s => {
                const chip = document.createElement("button");
                chip.type = "button";
                chip.className = "chip";
                chip.textContent = s;
                chip.addEventListener("click", () => askQuestion(s));
                chips.appendChild(chip);
            });
            pending.appendChild(chips);
        }

        if (!["help", "unknown", "read_only"].includes(reply.intent)) {
            const meta = document.createElement("div");
            meta.className = "chat-meta";
            meta.textContent = `Matched question type: ${reply.intent.replaceAll("_", " ")} · ${Math.round(reply.confidence * 100)}% similar`;
            pending.appendChild(meta);
        }

    } catch (error) {

        pending.classList.add("error");
        pending.textContent = error.message;

    } finally {

        sendBtn.disabled = false;
        input.focus();
        document.getElementById("chat-log").scrollTop = 1e9;
    }
}


function clearChat() {

    const log = document.getElementById("chat-log");
    const first = log.firstElementChild;
    log.replaceChildren(first);
}


async function recommendPlans(event) {

    event.preventDefault();

    const form = event.target;
    const button = document.getElementById("recommend-btn");
    const results = document.getElementById("plan-results");

    clearFormErrors(form);

    const read = name => {
        const value = numberValue(form.elements[name]);
        return Number.isNaN(value) ? 0 : value;
    };

    const needs = {
        DataGB: read("DataGB"),
        VoiceMinutes: read("VoiceMinutes"),
        SMS: read("SMS"),
        Budget: numberValue(form.elements.Budget) > 0 ? numberValue(form.elements.Budget) : null,
        PlanType: form.elements.PlanType.value || null
    };

    let ok = true;
    ["DataGB", "VoiceMinutes", "SMS"].forEach(name => {
        if (read(name) < 0) { setFieldError(form, name, "Cannot be negative"); ok = false; }
    });
    if (!ok) return;

    button.disabled = true;
    button.textContent = "Finding plans…";

    try {

        const data = await sendJSON("POST", "/ai/recommend-plans", needs);
        renderPlanResults(results, data);

    } catch (error) {

        showFormError(form, error.message);

    } finally {

        button.disabled = false;
        button.textContent = "Find the best plans";
    }
}


function renderPlanResults(container, data) {

    const items = data.recommendations || [];

    if (!items.length) {
        const empty = document.createElement("p");
        empty.className = "form-note";
        empty.textContent = "There are no plans to compare yet.";
        container.replaceChildren(empty);
        return;
    }

    const cards = items.map((plan, index) => {

        const card = document.createElement("div");
        card.className = "plan-card" + (index === 0 ? " top" : "");

        const head = document.createElement("div");
        head.className = "plan-card-head";

        const info = document.createElement("div");
        const name = document.createElement("h3");
        name.textContent = `${index + 1}. ${plan.PlanName}`;
        const specs = document.createElement("div");
        specs.className = "plan-specs";
        specs.textContent = `${plan.PlanType} · ${formatCurrency(plan.MonthlyPrice)}/month · ` +
            `${plan.DataAllowanceGB} GB · ${plan.VoiceMinutes} min · ${plan.SMSCount} SMS`;
        info.append(name, specs);

        const tags = document.createElement("div");
        tags.className = "plan-tags";
        if (plan.BestValue) {
            const tag = document.createElement("span");
            tag.className = "badge green";
            tag.textContent = "Best value";
            tags.appendChild(tag);
        }
        if (plan.IsCurrentPlan) {
            const tag = document.createElement("span");
            tag.className = "badge blue";
            tag.textContent = isCustomer() ? "Your current plan" : "Customer's current plan";
            tags.appendChild(tag);
        }
        if (tags.children.length) info.appendChild(tags);

        const score = document.createElement("div");
        score.className = "plan-score";
        score.textContent = `${plan.Score}`;
        const outOf = document.createElement("small");
        outOf.textContent = " / 100 match";
        score.appendChild(outOf);

        head.append(info, score);

        const bar = document.createElement("div");
        bar.className = "score-bar";
        const fill = document.createElement("span");
        fill.style.width = `${plan.Score}%`;
        bar.appendChild(fill);

        const list = document.createElement("ul");
        plan.Reasons.forEach(reason => {
            const li = document.createElement("li");
            li.className = "good";
            li.textContent = reason;
            list.appendChild(li);
        });
        plan.Warnings.forEach(warning => {
            const li = document.createElement("li");
            li.className = "bad";
            li.textContent = warning;
            list.appendChild(li);
        });

        card.append(head, bar, list);
        return card;
    });

    const note = document.createElement("p");
    note.className = "form-note";
    note.textContent = "Scores are based on clear rules: how well the plan covers your data, calls and SMS, " +
        "its price against your budget, and the plan type you chose.";

    container.replaceChildren(...cards, note);
}


/* =========================================================
   AI TICKET ASSISTANT (admin, on the Support Tickets page)
     GET /ai/tickets/{id}/assist
========================================================= */

let aiTicket = null;


function aiCategoryCell(ticket) {

    if (!ticket.AICategory) return "—";

    const span = document.createElement("span");
    span.className = "badge gray";
    span.textContent = ticket.AICategory;
    span.title = "Predicted by the AI ticket classifier";
    return span;
}


async function openTicketAssistant(ticket) {

    const dialog = document.getElementById("ai-ticket-dialog");
    const errorBox = dialog.querySelector(".form-error");
    const content = document.getElementById("ai-ticket-content");
    const loading = document.getElementById("ai-ticket-loading");
    const applyBtn = document.getElementById("ai-apply-priority-btn");
    const copyBtn = document.getElementById("ai-copy-reply-btn");

    aiTicket = null;
    errorBox.hidden = true;
    content.hidden = true;
    loading.hidden = false;
    applyBtn.hidden = true;
    copyBtn.hidden = true;

    document.getElementById("ai-ticket-title").textContent =
        `AI Assistant — Ticket #${ticket.TicketID}: ${formatValue(ticket.Subject)}`;

    dialog.showModal();

    try {

        const ai = await fetchAPI(`/ai/tickets/${ticket.TicketID}/assist`);
        aiTicket = { ...ai, Status: ticket.Status };

        document.getElementById("ai-ticket-category").textContent = ai.category;
        document.getElementById("ai-ticket-confidence").textContent =
            `${Math.round(ai.confidence * 100)}% confident` +
            (ai.lowConfidence ? " — unsure, please check" : "") +
            (ai.alternatives.length ? ` · next: ${ai.alternatives.map(a => a.category).join(", ")}` : "");

        document.getElementById("ai-ticket-priority").textContent =
            ai.suggestedPriority + (ai.suggestedPriority === ai.CurrentPriority ? " (same as now)" : ` (now ${ai.CurrentPriority})`);
        document.getElementById("ai-ticket-priority-reason").textContent = ai.priorityReason;

        document.getElementById("ai-ticket-keywords").textContent = ai.keyWords.length
            ? `Words that pointed to this category: ${ai.keyWords.join(", ")}`
            : "";

        document.getElementById("ai-ticket-reply").value = ai.draftReply;

        applyBtn.textContent = `Set priority to ${ai.suggestedPriority}`;
        applyBtn.hidden = ai.suggestedPriority === ai.CurrentPriority;
        copyBtn.hidden = false;
        content.hidden = false;

    } catch (error) {

        errorBox.textContent = error.message;
        errorBox.hidden = false;

    } finally {

        loading.hidden = true;
    }
}


async function applySuggestedPriority() {

    if (!aiTicket) return;

    const button = document.getElementById("ai-apply-priority-btn");
    button.disabled = true;

    try {

        await sendJSON("PUT", `/supporttickets/${aiTicket.TicketID}`, {
            Status: aiTicket.Status,
            Priority: aiTicket.suggestedPriority
        });

        showToast(`Ticket #${aiTicket.TicketID} priority set to ${aiTicket.suggestedPriority}`);
        button.hidden = true;
        loadTickets();

    } catch (error) {

        showToast(error.message, "error");

    } finally {

        button.disabled = false;
    }
}


async function copyDraftReply() {

    const text = document.getElementById("ai-ticket-reply").value;

    try {
        await navigator.clipboard.writeText(text);
        showToast("Reply copied — paste it into your email or message");
    } catch (_) {
        // Clipboard blocked: select the text so the user can press Ctrl+C
        const area = document.getElementById("ai-ticket-reply");
        area.focus();
        area.select();
        showToast("Press Ctrl+C to copy the selected reply");
    }
}


/* =========================================================
   SEARCH (every table)
   ---------------------------------------------------------
   Each search box has class "table-search" and
   data-target="<table body id>". Rows that don't contain the
   typed text are hidden.
========================================================= */

function applyTableSearch(tbodyId) {

    const input = document.querySelector(`.table-search[data-target="${tbodyId}"]`);
    const query = input ? input.value.toLowerCase().trim() : "";

    document.querySelectorAll(`#${tbodyId} tr`).forEach(row => {

        // Never hide the "Loading / No data / Failed" message row
        if (row.classList.contains("table-message")) return;

        row.style.display = !query || row.textContent.toLowerCase().includes(query) ? "" : "none";
    });
}


// Kept so older code that calls it still works
function searchCustomers() {
    applyTableSearch("customers-table");
}


/* =========================================================
   API CONNECTION CHECK
   ---------------------------------------------------------
   GET /health now tests SQL Server too:
     200 -> API online, database connected
     503 -> API online, database disconnected
     no response -> API offline (Uvicorn not running / blocked)
========================================================= */

function setTopbarStatus(state, text) {

    const el = document.getElementById("api-status");
    if (!el) return;

    el.className = "status " + state;
    el.replaceChildren();

    const dot = document.createElement("span");
    dot.className = "status-dot";

    el.append(dot, " " + text);
}


function setSystemItem(id, text, cssClass) {

    const el = document.getElementById(id);
    if (!el) return;

    el.textContent = text;
    el.className = cssClass;
}


// True while a health check is running (avoids running several at once)
let healthCheckRunning = false;


async function checkAPIConnection() {

    if (healthCheckRunning) return;
    healthCheckRunning = true;

    let isOnline = false;

    try {

        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT);

        const response = await fetch(`${API}/health`, { signal: controller.signal });
        clearTimeout(timer);

        let data = {};
        try { data = await response.json(); } catch (_) { /* not JSON */ }

        isOnline = true;

        setSystemItem("status-api", "Online", "online");
        setSystemItem("status-version", data.version ?? "—", "");

        if (response.ok && data.database === "connected") {

            setTopbarStatus("online", "API Connected");
            setSystemItem("status-db", "Connected", "online");

        } else {

            setTopbarStatus("warning", "Database Unavailable");
            setSystemItem("status-db", "Disconnected", "offline");
        }

    } catch (error) {

        console.error("API connection failed:", error);

        setTopbarStatus("offline", "API Offline");
        setSystemItem("status-api", "Offline", "offline");
        setSystemItem("status-db", "Unknown", "muted");
        setSystemItem("status-version", "—", "muted");
    }

    // If the API just came back, reload what's on screen automatically
    if (apiWasOnline === false && isOnline) {

        console.log("API is back online");

        if (currentUser) {
            SECTION_LOADERS[currentSection]();
        } else {
            restoreSession();
        }
    }

    apiWasOnline = isOnline;
    healthCheckRunning = false;
}


/* =========================================================
   START APPLICATION
========================================================= */

document.addEventListener("DOMContentLoaded", () => {

    console.log("Telecom Management System started. API:", API);

    // Sidebar links and the "View All" button
    document.querySelectorAll("[data-section]").forEach(element => {
        element.addEventListener("click", event => {
            event.preventDefault();
            showSection(element.dataset.section);
        });
    });

    // Live search while typing (every table)
    document.querySelectorAll(".table-search").forEach(input => {
        input.addEventListener("input", () => applyTableSearch(input.dataset.target));
    });

    // Customer form: open, save, close
    document.getElementById("add-customer-btn")
        ?.addEventListener("click", () => openCustomerForm());

    document.getElementById("customer-form")
        ?.addEventListener("submit", saveCustomer);

    // SIM form: open, save
    document.getElementById("add-sim-btn")
        ?.addEventListener("click", () => openSIMForm());

    document.getElementById("sim-form")
        ?.addEventListener("submit", saveSIM);

    // Plans, recharges, bills, payments, tickets: buttons and forms
    const on = (id, eventName, handler) =>
        document.getElementById(id)?.addEventListener(eventName, handler);

    on("add-plan-btn", "click", () => openPlanForm());
    on("plan-form", "submit", savePlan);

    on("add-recharge-btn", "click", () => openRechargeForm());
    on("recharge-form", "submit", saveRecharge);

    on("add-bill-btn", "click", () => openBillForm());
    on("bill-form", "submit", saveBill);
    on("update-overdue-btn", "click", updateOverdueBills);
    document.querySelector("#bill-form [name=BaseAmount]")
        ?.addEventListener("input", updateBillPreview);

    on("add-payment-btn", "click", () => openPaymentForm());
    on("payment-form", "submit", savePayment);

    on("add-ticket-btn", "click", () => openTicketForm());
    on("ticket-form", "submit", saveTicket);

    // Data usage and churn risk
    on("add-usage-btn", "click", () => openUsageForm());
    on("usage-form", "submit", saveUsage);
    on("demo-usage-btn", "click", generateDemoUsage);
    on("remove-demo-usage-btn", "click", removeDemoUsage);
    on("usage-records-days", "change", () => loadUsage());
    document.querySelectorAll("#churn-filter .chip").forEach(chip => {
        chip.addEventListener("click", () => setChurnFilter(chip.dataset.level));
    });

    // Every "Cancel" / "✕" button closes the pop-up it is inside
    document.querySelectorAll("[data-close-dialog]").forEach(btn => {
        btn.addEventListener("click", () => btn.closest("dialog").close());
    });

    // Back/forward browser buttons
    window.addEventListener("hashchange", () => {
        const id = location.hash.slice(1);
        if (id && id !== currentSection) showSection(id);
    });

    // Check the backend now, then every 15 seconds
    checkAPIConnection();
    setInterval(checkAPIConnection, HEALTH_CHECK_INTERVAL);

    // Login screen, user menu, password and user forms
    on("login-form", "submit", submitLoginForm);
    on("logout-btn", "click", () => logout());
    on("change-password-btn", "click", () => openPasswordForm());
    on("password-form", "submit", savePassword);
    on("add-user-btn", "click", () => openUserForm());
    on("user-form", "submit", saveUser);
    document.querySelector("#user-form [name=Role]")
        ?.addEventListener("change", updateUserFormRole);

    // AI assistant page and AI ticket tools
    on("chat-form", "submit", event => {
        event.preventDefault();
        askQuestion(event.target.elements.Question.value);
    });
    on("chat-clear-btn", "click", clearChat);
    on("plan-recommend-form", "submit", recommendPlans);
    on("ai-apply-priority-btn", "click", applySuggestedPriority);
    on("ai-copy-reply-btn", "click", copyDraftReply);

    // Logged in before? Continue that session. Otherwise show the login screen.
    restoreSession();
});
