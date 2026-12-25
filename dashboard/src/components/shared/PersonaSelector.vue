<template>
  <BaseFolderItemSelector
    :model-value="pickerValue"
    @update:model-value="handleUpdate"
    :folder-tree="folderTree"
    :items="selectablePersonas as any"
    :tree-loading="treeLoading"
    :items-loading="itemsLoading"
    :labels="labels"
    :show-create-button="true"
    :show-edit-button="true"
    item-id-field="persona_id"
    item-name-field="name"
    item-description-field="system_prompt"
    :display-value-formatter="formatDisplayValue"
    @navigate="handleNavigate"
    @create="openCreatePersona"
    @edit="openEditPersona"
  />

  <!-- 创建/编辑人格对话框 -->
  <PersonaForm
    v-model="showPersonaDialog"
    :editing-persona="editingPersona ?? undefined"
    :current-folder-id="currentFolderId ?? undefined"
    :current-folder-name="currentFolderName ?? undefined"
    @saved="handlePersonaSaved"
    @dialogue-sent="handleDialogueSent"
    @deleted="handlePersonaDeleted"
    @error="handleError"
  />

  <v-snackbar
    v-model="noticeVisible"
    :color="noticeColor"
    timeout="4000"
    location="bottom"
  >
    {{ noticeMessage }}
  </v-snackbar>
</template>

<script setup lang="ts">
import { ref, computed, onMounted , onBeforeUnmount } from "vue";
import { personaApi } from "@/api/v1";
import BaseFolderItemSelector from "@/components/folder/BaseFolderItemSelector.vue";
import PersonaForm from "./PersonaForm.vue";
import { useI18n, useModuleI18n } from "@/i18n/composables";
import type { FolderTreeNode } from "@/components/folder/types";

interface Persona {
  persona_id: string;
  system_prompt: string;
  custom_error_message?: string | null;
  folder_id?: string | null;
  [key: string]: any;
}

const props = defineProps({
  modelValue: {
    type: String,
    default: "",
  },
  buttonText: {
    type: String,
    default: "",
  },
});

const emit = defineEmits(["update:modelValue"]);
const { t } = useI18n();
const { tm } = useModuleI18n("core.shared");

// 状态
const folderTree = ref<FolderTreeNode[]>([]);
const currentPersonas = ref<Persona[]>([]);
const treeLoading = ref(false);
const itemsLoading = ref(false);
const showPersonaDialog = ref(false);
const editingPersona = ref<Persona | null>(null);
const currentFolderId = ref<string | null>(null);
const noticeVisible = ref(false);
const noticeMessage = ref("");
const noticeColor = ref<"success" | "error">("success");
const INHERIT_VALUE = "[%Inherit]";
let lastSavedPersonaId = "";

const pickerValue = computed(() =>
  props.modelValue === "" ? INHERIT_VALUE : props.modelValue,
);

function showNotice(message: string, color: "success" | "error" = "success") {
  noticeMessage.value = message;
  noticeColor.value = color;
  noticeVisible.value = true;
}

function handleDialogueSent(message: string) {
  showNotice(message || tm("personaSelector.dialogueSent"), "success");
  loadPersonasInFolder(currentFolderId.value);
}

// 默认人格：映射显示名，并在根目录保持置顶（与旧版选择器行为一致）
const selectablePersonas = computed(() => {
  const personas = currentPersonas.value.map((persona) => ({
    ...persona,
    name: formatDisplayValue(persona.persona_id),
  }));
  const inheritPersona: Persona = {
    persona_id: INHERIT_VALUE,
    name: tm("personaSelector.inherit"),
    system_prompt: tm("personaSelector.inheritDescription"),
  };
  const noPersona: Persona = {
    persona_id: "[%None]",
    name: formatDisplayValue("[%None]"),
    system_prompt: tm("personaSelector.noPersonaDescription"),
  };
  if (currentFolderId.value !== null) {
    return [inheritPersona, noPersona, ...personas];
  }
  const defaultIndex = personas.findIndex(
    (persona) => persona.persona_id === "default",
  );
  if (defaultIndex <= 0) {
    return [inheritPersona, noPersona, ...personas];
  }
  const [defaultPersona] = personas.splice(defaultIndex, 1);
  return [defaultPersona, inheritPersona, noPersona, ...personas];
});

// 递归查找文件夹名称
function findFolderName(
  nodes: FolderTreeNode[],
  folderId: string,
): string | null {
  for (const node of nodes) {
    if (node.folder_id === folderId) {
      return node.name;
    }
    if (node.children && node.children.length > 0) {
      const found = findFolderName(node.children, folderId);
      if (found) return found;
    }
  }
  return null;
}

// 当前文件夹名称
const currentFolderName = computed(() => {
  if (!currentFolderId.value) {
    return null; // 根目录，PersonaForm 会使用 tm('form.rootFolder')
  }
  return findFolderName(folderTree.value, currentFolderId.value);
});

// 标签配置
const labels = computed(() => ({
  dialogTitle: tm("personaSelector.dialogTitle"),
  notSelected: tm("personaSelector.notSelected"),
  buttonText: props.buttonText || tm("personaSelector.buttonText"),
  noItems: tm("personaSelector.noPersonas"),
  defaultItem: tm("personaSelector.defaultPersona"),
  noDescription: tm("personaSelector.noDescription"),
  createButton: tm("personaSelector.createPersona"),
  editButton: tm("personaSelector.editPersona"),
  confirmButton: t("core.common.confirm"),
  cancelButton: t("core.common.cancel"),
  rootFolder: tm("personaSelector.rootFolder"),
  emptyFolder: tm("personaSelector.emptyFolder"),
}));

// 格式化显示值
function formatDisplayValue(value: string): string {
  if (value === "" || value === INHERIT_VALUE) {
    return tm("personaSelector.inherit");
  }
  if (value === "default") {
    return tm("personaSelector.defaultPersona");
  }
  if (value === "[%None]") {
    return tm("personaSelector.noPersona");
  }
  return value;
}

// 处理值更新
function handleUpdate(value: string) {
  emit("update:modelValue", value === INHERIT_VALUE ? "" : value);
}

// 加载文件夹树
async function loadFolderTree() {
  treeLoading.value = true;
  try {
    const response = await personaApi.tree();
    if (response.data.status === "ok") {
      folderTree.value = response.data.data || [];
    }
  } catch (error) {
    console.error("加载文件夹树失败:", error);
    folderTree.value = [];
  } finally {
    treeLoading.value = false;
  }
}

let listRequestSeq = 0;

// 加载指定文件夹的人格
async function loadPersonasInFolder(folderId: string | null) {
  const seq = ++listRequestSeq;
  itemsLoading.value = true;
  try {
    const response = await personaApi.list(folderId);
    if (seq !== listRequestSeq) return;
    if (response.data.status === "ok") {
      currentPersonas.value = response.data.data || [];
    }
  } catch (error) {
    if (seq !== listRequestSeq) return;
    console.error("加载人格列表失败:", error);
    currentPersonas.value = [];
  } finally {
    if (seq === listRequestSeq) {
      itemsLoading.value = false;
    }
  }
}

// 处理文件夹导航
async function handleNavigate(folderId: string | null) {
  currentFolderId.value = folderId;
  listRequestSeq += 1;
  await loadPersonasInFolder(folderId);
}

// 打开创建人格对话框
function openCreatePersona() {
  editingPersona.value = null;
  showPersonaDialog.value = true;
}

// 打开编辑人格对话框
function openEditPersona(persona: Persona) {
  if (
    !persona.persona_id ||
    persona.persona_id === "[%None]" ||
    persona.persona_id === INHERIT_VALUE
  ) {
    return;
  }
  editingPersona.value = persona;
  showPersonaDialog.value = true;
}

// 人格保存成功（创建或编辑）
async function handlePersonaSaved(message: string, meta?: any) {
  const savedPersonaId =
    meta?.persona_id || editingPersona.value?.persona_id || lastSavedPersonaId;
  if (savedPersonaId) {
    lastSavedPersonaId = savedPersonaId;
  }
  if (!meta?.created) {
    showPersonaDialog.value = false;
    editingPersona.value = null;
  }
  await loadPersonasInFolder(currentFolderId.value);
  window.dispatchEvent(
    new CustomEvent("astrbot:persona-saved", {
      detail: { persona_id: savedPersonaId, created: Boolean(meta?.created) },
    }),
  );
}

async function handlePersonaDeleted(message: string) {
  const deletedId = editingPersona.value?.persona_id || lastSavedPersonaId;
  lastSavedPersonaId = "";
  showPersonaDialog.value = false;
  editingPersona.value = null;
  await loadPersonasInFolder(currentFolderId.value);
  await loadFolderTree();
  if (props.modelValue && props.modelValue === deletedId) {
    emit("update:modelValue", "");
  }
  window.dispatchEvent(
    new CustomEvent("astrbot:persona-saved", {
      detail: { persona_id: deletedId, deleted: true },
    }),
  );
}

// 错误处理
function handleError(error: string) {
  showNotice(error || tm("personaSelector.saveError"), "error");
}

// 初始化加载文件夹树
onMounted(() => {
  loadFolderTree();
  window.addEventListener("astrbot:persona-saved", onExternalPersonaSaved);
});

onBeforeUnmount(() => {
  window.removeEventListener("astrbot:persona-saved", onExternalPersonaSaved);
});

function onExternalPersonaSaved(event: Event) {
  const detail = (event as CustomEvent)?.detail || {};
  void loadPersonasInFolder(currentFolderId.value);
  if (
    detail.deleted &&
    typeof detail.persona_id === "string" &&
    props.modelValue === detail.persona_id
  ) {
    emit("update:modelValue", "");
  }
}
</script>

<style scoped>
/* 样式继承自 BaseFolderItemSelector */
</style>
