(function () {
  var table = document.querySelector(".uzhv-okrug-table");
  if (!table) return;
  var canChange = table.getAttribute("data-can-change") === "1";
  var hidePersonal = table.getAttribute("data-hide-personal") === "1";
  var personal = { residents: 1, privat_names: 1, rights_info: 1 };
  var longFields = {
    residents: 1,
    privat_names: 1,
    exclude_info: 1,
    exclude_extra: 1,
    rights_info: 1,
    rights_extra: 1,
    service_order: 1,
    uk_data: 1,
    uk_name: 1,
    street: 1,
    purpose: 1,
    emergency: 1,
    justice_request: 1
  };
  var csrf = document.querySelector("[name=csrfmiddlewaretoken]");
  var token = csrf ? csrf.value : "";

  function cellValue(td) {
    var stored = td.getAttribute("data-value");
    if (stored !== null) return stored;
    var text = (td.textContent || "").trim();
    return text === "—" ? "" : text;
  }

  function escapeHtml(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function startEdit(td) {
    if (!canChange || td.querySelector("input, select, textarea")) return;
    var field = td.getAttribute("data-field");
    if (!field) return;
    if (hidePersonal && personal[field]) return;
    var row = td.parentElement.getAttribute("data-row");
    var current = cellValue(td);
    var originalHtml = td.innerHTML;
    var input = field === "district" ? document.createElement("select") : (longFields[field] ? document.createElement("textarea") : document.createElement("input"));
    if (field === "district") {
      [["западный", "Западный"], ["центральный", "Центральный"], ["прикубанский", "Прикубанский"], ["карасунский", "Карасунский"]].forEach(function (item) {
        var option = document.createElement("option");
        option.value = item[0];
        option.textContent = item[1];
        if (item[0] === current) option.selected = true;
        input.appendChild(option);
      });
    } else if (longFields[field]) {
      input.value = current;
      input.rows = 3;
    } else {
      input.type = "text";
      input.value = current;
    }
    input.className = "form-control form-control-sm";
    td.classList.add("is-editing");
    td.textContent = "";
    td.appendChild(input);
    input.focus();
    if (input.setSelectionRange && input.value) input.setSelectionRange(0, input.value.length);
    var closed = false;
    function finish(save) {
      if (closed) return;
      closed = true;
      td.classList.remove("is-editing");
      if (!save) {
        td.innerHTML = originalHtml;
        return;
      }
      var next = input.value;
      var body = new URLSearchParams();
      body.set("field", field);
      body.set("value", next);
      fetch("/uzhv/fund/okrug/" + row + "/cell/", {
        method: "POST",
        headers: { "X-CSRFToken": token, "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString(),
      }).then(function (response) { return response.json().then(function (data) { return { ok: response.ok, data: data }; }); })
        .then(function (result) {
          if (!result.ok || !result.data.ok) {
            td.innerHTML = originalHtml;
            window.alert((result.data && result.data.error) || "Строку сохранить не удалось");
            return;
          }
          var shown = result.data.value || "";
          if (field === "district") {
            td.setAttribute("data-value", shown);
            td.textContent = input.options[input.selectedIndex].textContent;
          } else if (field === "flat") {
            td.innerHTML = "";
            var link = document.createElement("a");
            link.href = td.getAttribute("data-premise") || "#";
            link.textContent = shown || "—";
            td.appendChild(link);
          } else {
            td.textContent = shown || "—";
          }
        }).catch(function () {
          td.innerHTML = originalHtml;
        });
    }
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", function () { finish(true); });
  }

  table.addEventListener("dblclick", function (event) {
    var td = event.target.closest("td[data-field]");
    if (td) startEdit(td);
  });

  document.querySelectorAll(".okrug-history").forEach(function (button) {
    button.addEventListener("click", function () {
      var box = document.getElementById("okrug-history-box");
      fetch(button.getAttribute("data-url")).then(function (response) { return response.json(); }).then(function (data) {
        if (!box) return;
        box.hidden = false;
        if (!data.items || !data.items.length) {
          box.textContent = "Правок по этой строке ещё нет.";
          return;
        }
        box.innerHTML = data.items.map(function (item) {
          return "<div>" + escapeHtml(item.when) + " · " + escapeHtml(item.actor || "система") + " · " + escapeHtml(item.field) + ": " + escapeHtml(item.old || "—") + " → " + escapeHtml(item.new || "—") + "</div>";
        }).join("");
      });
    });
  });

  document.querySelectorAll(".okrug-exclude").forEach(function (button) {
    button.addEventListener("click", function () {
      var reason = window.prompt("Причина исключения из реестра");
      if (!reason) return;
      var form = document.getElementById("okrug-exclude-form");
      if (!form) return;
      document.getElementById("okrug-exclude-row").value = button.getAttribute("data-row");
      document.getElementById("okrug-exclude-reason").value = reason;
      form.submit();
    });
  });
})();
