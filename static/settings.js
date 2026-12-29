// Vault-wide branding is visible before login. Project layouts require access.
let brand, draft, icon, tab;
function iconUrl(value) {
  return value === "book" ? "/static/favicon.svg" : value === "code" ? "/static/code.svg" : value;
}

function applyBrand(value) {
  brand = value;
  $("brandName").textContent = document.title = value.name;
  $("authIcon").src = $("brandImage").src = $("tabIcon").href = iconUrl(value.icon);
  $("touchIcon").href = value.icon === "book" ? "/static/apple-touch-icon.png" : iconUrl(value.icon);
}

function typeInfo(id) {
  const item = layout.types.find(t => t.id === id);
  const meta = Object.hasOwn(KIND_META,id) ? KIND_META[id] : KIND_META.other;
  return {...meta, label:item?.label || "Other"};
}

function renderTypes() {
  $("filters").replaceChildren();
  $("elKind").replaceChildren();
  for (const {id} of [{id:"all"}, ...layout.types]) {
    const info = typeInfo(id);
    const chip = document.createElement("button");
    chip.className = "chip" + (currentKind === id ? " active" : "");
    chip.textContent = id === "all" ? "All" : info.emoji + " " + info.label;
    if (id !== "all") $("elKind").add(new Option(chip.textContent, id));
    chip.onclick = () => {
      currentKind = id;
      renderTypes();
      loadElements();
    };
    $("filters").append(chip);
  }
}

function showValues(card, el) {
  const summary = layout.fields.filter(f => el.custom_values[f.id]).map(
    f => f.label + " · " + el.custom_values[f.id]);
  if (!summary.length) return;
  const line = document.createElement("div");
  line.className = "extra";
  line.textContent = summary.join("     /     ");
  card.append(line);
}

const core = {name:"Name",kind:"Type",status:"Status",tags:"Tags",body:"Content"};
function renderFields(el, readOnly) {
  for (const [key,name] of Object.entries(layout.labels)) {
    const id = "el" + key[0].toUpperCase() + key.slice(1);
    const label = $(id).parentElement.querySelector("label");
    $(id).parentElement.hidden = layout.removed.includes(key);
    label.textContent = name;
    label.htmlFor = id;
  }
  $("customFields").replaceChildren();
  for (const f of layout.fields) {
    const label = document.createElement("label");
    label.textContent = f.label;
    const input = document.createElement(f.type === "multiline" ? "textarea" : "input");
    input.id = f.id;
    input.disabled = !!readOnly;
    input.maxLength = 16000;
    input.value = el?.custom_values[f.id] || "";
    label.append(input);
    $("customFields").append(label);
  }
}

function chooseIcon(value) {
  icon = value;
  $("iconPreview").src = iconUrl(value);
}
$("bookIcon").onclick = () => chooseIcon("book");
$("codeIcon").onclick = () => chooseIcon("code");
$("uploadIcon").onclick = () => $("imageFile").click();
$("resetBrand").onclick = () => {
  chooseIcon("book");
  $("appName").value = "Story Vault";
};
$("imageFile").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    if (file.size > 4*1024*1024 || !["image/png","image/jpeg","image/webp"].includes(file.type)) throw Error();
    const image = await createImageBitmap(file);
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 128;
    const scale = 128 / Math.max(image.width, image.height);
    const w = image.width*scale, h = image.height*scale;
    canvas.getContext("2d").drawImage(image, (128-w)/2, (128-h)/2, w, h);
    image.close();
    chooseIcon(canvas.toDataURL("image/png"));
    $("settingsError").textContent = "";
  } catch {
    $("settingsError").textContent = "Choose a valid PNG, JPEG or WebP up to 4 MB.";
  }
};

function openTab(name) {
  tab = name;
  $("appearance").hidden = name !== "appearance";
  $("projectOptions").hidden = name === "appearance";
  $("fields").hidden = name !== "fields";
  $("types").hidden = name !== "types";
  $("settingsSave").textContent = name === "appearance" ? "Save appearance" : "Save project layout";
  $("settingsError").textContent = "";
  for (const button of document.querySelectorAll("#settings nav button")) {
    button.classList.toggle("active",button.dataset.tab === name);
    button.disabled = !layout && button.dataset.tab !== "appearance";
    button.onclick = () => openTab(button.dataset.tab);
  }
}

function labelInput(value, title, change) {
  const input = document.createElement("input");
  input.value = value;
  input.placeholder = title;
  input.setAttribute("aria-label", title);
  input.maxLength = 48;
  input.oninput = () => change(input.value.trim());
  return input;
}

function drawLayout() {
  $("coreFields").replaceChildren();
  for (const [key, label] of Object.entries(core)) {
    const group = document.createElement("label");
    group.textContent = label;
    const input = labelInput(draft.labels[key],label,value => draft.labels[key] = value);
    group.append(input);
    if (["body","tags","status"].includes(key)) {
      const button = document.createElement("button");
      button.type = "button";
      input.disabled = draft.removed.includes(key);
      button.textContent = input.disabled ? "Add back" : "Delete";
      button.setAttribute("aria-label",button.textContent+" "+label);
      button.onclick = () => {
        if (input.disabled) draft.removed = draft.removed.filter(k => k !== key);
        else draft.removed.push(key);
        drawLayout();
      };
      group.append(button);
    }
    $("coreFields").append(group);
  }
  for (const key of ["fields","types"]) {
    const list = $(key === "fields" ? "fieldRows" : "typeRows");
    list.replaceChildren();
    for (const item of draft[key]) {
      const row = document.createElement("div");
      row.className = "row";
      row.append(labelInput(item.label,key === "fields" ? "Field name" : "Type name", value => item.label = value));
      if (key === "fields") {
        const select = document.createElement("select");
        select.setAttribute("aria-label","Field format");
        select.add(new Option("Short text","text"));
        select.add(new Option("Long text","multiline"));
        select.value = item.type;
        select.onchange = () => item.type = select.value;
        row.append(select);
      }
      const remove = document.createElement("button");
      remove.textContent = item.id === "other" ? "Fallback" : "Delete";
      remove.disabled = item.id === "other";
      remove.onclick = () => {
        draft[key] = draft[key].filter(f => f !== item);
        drawLayout();
      };
      row.append(remove);
      list.append(row);
    }
  }
}

function newId() {
  return "x" + Array.from(crypto.getRandomValues(new Uint8Array(8)), n => n.toString(16).padStart(2,"0")).join("");
}
$("addField").onclick = () => {
  draft.fields.push({id:newId(),label:"",type:"text"});
  drawLayout();
  $("fieldRows").lastChild.firstChild.focus();
};
$("addType").onclick = () => {
  draft.types.push({id:newId(),label:""});
  drawLayout();
  $("typeRows").lastChild.firstChild.focus();
};
$("softwareLayout").onclick = () => {
  if (!confirm("Apply software labels to the draft and add delivery fields? Existing elements and custom fields will be kept.")) return;
  const terms = {character:"Component", location:"Environment", plot:"Milestone", note:"Task",
    voice:"Design guideline",reference:"Specification",psychology:"User story",canon:"Decision",
    rejected:"Rejected approach",reader:"Test case",handoff:"Handoff"};
  for (const t of draft.types) if (terms[t.id]) t.label = terms[t.id];
  draft.labels = {name:"Title",kind:"Category",tags:"Labels",body:"Description",status:"Review state"};
  for (const label of ["Owner","Issue ID","Acceptance criteria"]) {
    if (!draft.fields.some(f => f.label.toLowerCase() === label.toLowerCase())) {
      draft.fields.push({id:newId(),label,type:label === "Acceptance criteria" ? "multiline" : "text"});
    }
  }
  drawLayout();
  openTab("fields");
};

$("btnSettings").onclick = () => {
  $("appName").value = brand.name;
  chooseIcon(brand.icon);
  draft = structuredClone(layout);
  if (draft) {
    $("layoutProject").textContent = currentProject.name;
    drawLayout();
  }
  openTab("appearance");
  $("settings").showModal();
};
$("settingsClose").onclick = () => $("settings").close();
$("settingsSave").onclick = async () => {
  $("settingsSave").disabled = true;
  try {
    if (tab === "appearance") {
      applyBrand(await api("PUT","/api/branding",{name:$("appName").value,icon}));
    } else {
      const removed = key => layout[key].filter(f => !draft[key].some(t => t.id === f.id)).map(f => f.label);
      const fields = removed("fields"), types = removed("types");
      fields.push(...draft.removed.filter(k => !layout.removed.includes(k)).map(k => layout.labels[k]));
      const warnings = [];
      if (fields.length) warnings.push("Permanently delete these fields and all their values, including private elements? " + fields.join(", "));
      if (types.length) warnings.push("Move these types to the fallback category? " + types.join(", "));
      if (warnings.length && !confirm(currentProject.name+"\n\n"+warnings.join("\n"))) return;
      layout = await api("PUT","/api/projects/"+currentProject.id+"/layout",{...draft,confirmRemoval:!!warnings.length});
      currentKind = "all";
      renderTypes();
      await loadElements();
    }
    $("settings").close();
  } catch (e) {
    $("settingsError").textContent = e.message;
  } finally {
    $("settingsSave").disabled = false;
  }
};
