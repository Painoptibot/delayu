"use strict";

(function () {
  var data = window.DELAYU_HOME_CHARTS || {};
  if (typeof ApexCharts === "undefined") {
    return;
  }

  var headingColor = "#1f1b16";
  var labelColor = "#6c757d";
  var primary = "#3d8bfd";
  var success = "#1aa179";
  var colors = ["#3d8bfd", "#1aa179", "#e8890c", "#8b6cff", "#6c757d"];
  var fontFamily = "inherit";
  if (typeof config !== "undefined" && config.colors) {
    headingColor = config.colors.headingColor || headingColor;
    labelColor = config.colors.textMuted || labelColor;
    primary = config.colors.primary || primary;
    success = config.colors.success || success;
    colors = [
      config.colors.primary,
      config.colors.success || "#1aa179",
      config.colors.warning || "#e8890c",
      config.colors.info || "#3d8bfd",
      config.colors.secondary || "#6c757d",
    ];
    fontFamily = config.fontFamily || fontFamily;
  }

  var donutEl = document.querySelector("#delayuHomeDonut");
  if (donutEl && data.donut && data.donut.series && data.donut.series.length) {
    new ApexCharts(donutEl, {
      chart: {
        type: "donut",
        height: 280,
        parentHeightOffset: 0,
        fontFamily: fontFamily,
        toolbar: { show: false },
      },
      labels: data.donut.labels,
      series: data.donut.series,
      colors: colors,
      stroke: { width: 0 },
      dataLabels: { enabled: false },
      legend: {
        show: true,
        position: "bottom",
        fontSize: "13px",
        fontFamily: fontFamily,
        labels: { colors: headingColor },
        markers: { width: 8, height: 8 },
      },
      plotOptions: {
        pie: {
          donut: {
            size: "68%",
            labels: {
              show: true,
              name: { color: labelColor, fontSize: "13px" },
              value: {
                color: headingColor,
                fontSize: "1.5rem",
                fontWeight: 600,
              },
              total: {
                show: true,
                label: "Всего",
                color: labelColor,
                formatter: function (w) {
                  return w.globals.seriesTotals.reduce(function (sum, value) {
                    return sum + value;
                  }, 0);
                },
              },
            },
          },
        },
      },
    }).render();
  }

  var areaEl = document.querySelector("#delayuHomeArea");
  if (areaEl && data.area && data.area.series && data.area.series.length) {
    new ApexCharts(areaEl, {
      chart: {
        type: "area",
        height: 280,
        parentHeightOffset: 0,
        toolbar: { show: false },
        fontFamily: fontFamily,
      },
      series: [{ name: data.area.title || "Поступления", data: data.area.series }],
      colors: [primary],
      stroke: { curve: "smooth", width: 3 },
      fill: {
        type: "gradient",
        gradient: {
          shadeIntensity: 0.6,
          opacityFrom: 0.35,
          opacityTo: 0.05,
          stops: [0, 90, 100],
        },
      },
      dataLabels: { enabled: false },
      legend: { show: false },
      grid: {
        strokeDashArray: 6,
        padding: { left: 8, right: 8 },
      },
      xaxis: {
        categories: data.area.labels || [],
        labels: { style: { colors: labelColor, fontSize: "13px", fontFamily: fontFamily } },
        axisBorder: { show: false },
        axisTicks: { show: false },
      },
      yaxis: {
        labels: { style: { colors: labelColor, fontSize: "12px" } },
      },
      markers: {
        size: 4,
        strokeWidth: 2,
        strokeColors: primary,
        colors: ["#fff"],
      },
    }).render();
  }

  var radialEl = document.querySelector("#delayuHomeRadial");
  if (radialEl && data.radial && data.radial.value !== undefined) {
    new ApexCharts(radialEl, {
      chart: {
        type: "radialBar",
        height: 220,
        sparkline: { enabled: true },
        fontFamily: fontFamily,
      },
      series: [data.radial.value],
      labels: [data.radial.label || ""],
      colors: [success],
      stroke: { lineCap: "round" },
      plotOptions: {
        radialBar: {
          hollow: { size: "62%" },
          track: { background: "#eef0f4" },
          dataLabels: {
            name: { show: false },
            value: {
              show: true,
              offsetY: 8,
              fontSize: "1.35rem",
              fontWeight: 600,
              color: headingColor,
              formatter: function (val) {
                return Math.round(val) + "%";
              },
            },
          },
        },
      },
    }).render();
  }

  function donut(selector, block) {
    var el = document.querySelector(selector);
    if (!el || !block || !block.series || !block.series.length) return;
    new ApexCharts(el, {
      chart: { type: "donut", height: 260, fontFamily: fontFamily, toolbar: { show: false } },
      labels: block.labels,
      series: block.series,
      colors: colors,
      stroke: { width: 0 },
      dataLabels: { enabled: false },
      legend: {
        show: true,
        position: "bottom",
        fontSize: "13px",
        fontFamily: fontFamily,
        labels: { colors: headingColor },
      },
      plotOptions: {
        pie: {
          donut: {
            size: "68%",
            labels: {
              show: true,
              value: { color: headingColor, fontSize: "1.35rem", fontWeight: 600 },
              total: {
                show: true,
                label: "Всего",
                color: labelColor,
                formatter: function (w) {
                  return w.globals.seriesTotals.reduce(function (sum, value) {
                    return sum + value;
                  }, 0);
                },
              },
            },
          },
        },
      },
    }).render();
  }

  function columns(selector, block) {
    var el = document.querySelector(selector);
    if (!el || !block || !block.series || !block.series.length) return;
    new ApexCharts(el, {
      chart: { type: "bar", height: 260, fontFamily: fontFamily, toolbar: { show: false } },
      series: [{ name: block.title || "Значение", data: block.series }],
      colors: colors,
      plotOptions: {
        bar: { borderRadius: 6, columnWidth: "52%", distributed: true },
      },
      dataLabels: { enabled: false },
      legend: { show: false },
      grid: { strokeDashArray: 6 },
      xaxis: {
        categories: block.labels || [],
        labels: { style: { colors: labelColor, fontSize: "12px", fontFamily: fontFamily } },
      },
      yaxis: { labels: { style: { colors: labelColor, fontSize: "12px" } } },
    }).render();
  }

  function horizontal(selector, block) {
    var el = document.querySelector(selector);
    if (!el || !block || !block.series || !block.series.length) return;
    new ApexCharts(el, {
      chart: {
        type: "bar",
        height: Math.max(220, (block.labels || []).length * 48),
        fontFamily: fontFamily,
        toolbar: { show: false },
      },
      series: [{ name: block.title || "Значение", data: block.series }],
      colors: colors,
      plotOptions: {
        bar: { horizontal: true, borderRadius: 6, barHeight: "58%", distributed: true },
      },
      dataLabels: {
        enabled: true,
        textAnchor: "start",
        offsetX: 8,
        style: { colors: [headingColor], fontSize: "12px", fontWeight: 600 },
      },
      legend: { show: false },
      grid: { strokeDashArray: 6 },
      xaxis: {
        categories: block.labels || [],
        labels: { style: { colors: labelColor, fontSize: "12px" } },
      },
      yaxis: {
        labels: {
          maxWidth: 168,
          style: { colors: headingColor, fontSize: "13px", fontWeight: 500 },
        },
      },
    }).render();
  }

  function radial(selector, block, color) {
    var el = document.querySelector(selector);
    if (!el || !block || block.value === undefined) return;
    new ApexCharts(el, {
      chart: { type: "radialBar", height: 220, sparkline: { enabled: true }, fontFamily: fontFamily },
      series: [block.value],
      colors: [color],
      stroke: { lineCap: "round" },
      plotOptions: {
        radialBar: {
          hollow: { size: "62%" },
          track: { background: "#eef0f4" },
          dataLabels: {
            name: { show: false },
            value: {
              show: true,
              offsetY: 8,
              fontSize: "1.35rem",
              fontWeight: 600,
              color: headingColor,
              formatter: function (val) {
                return Math.round(val) + "%";
              },
            },
          },
        },
      },
    }).render();
  }

  donut("#delayuHomeConclusions", data.conclusion_donut);
  horizontal("#delayuHomeVisits", data.visit_columns);
  columns("#delayuHomeDecades", data.decade_columns);
  horizontal("#delayuHomeContracts", data.contract_bars);
  radial("#delayuHomeActive", data.active_radial, primary);

  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  document.querySelectorAll("[data-count-up]").forEach(function (el) {
    var target = parseInt(el.getAttribute("data-count-up"), 10) || 0;
    if (reduceMotion) {
      el.textContent = target.toLocaleString("ru-RU");
      return;
    }
    var started = performance.now();
    function frame(now) {
      var progress = Math.min(1, (now - started) / 1200);
      var eased = 1 - Math.pow(1 - progress, 2);
      el.textContent = Math.round(target * eased).toLocaleString("ru-RU");
      if (progress < 1) {
        window.requestAnimationFrame(frame);
      }
    }
    window.requestAnimationFrame(frame);
  });
})();
