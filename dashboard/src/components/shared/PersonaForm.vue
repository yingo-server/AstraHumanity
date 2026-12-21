<template>
  <v-dialog
    v-model="showDialog"
    :max-width="$vuetify.display.smAndDown ? undefined : '1200px'"
    scrollable
    persistent
  >
    <v-card
      class="persona-form-card"
      :class="{ 'persona-form-card-mobile': $vuetify.display.smAndDown }"
    >
      <v-card-title class="persona-form-title text-h3 pa-4 pb-0 pl-6">
        {{
          activePersonaId ? tm("dialog.edit.title") : tm("dialog.create.title")
        }}
      </v-card-title>

      <v-card-text class="persona-form-content">
        <v-alert
          v-if="!activePersonaId"
          type="info"
          variant="tonal"
          density="compact"
          class="mb-4"
          icon="mdi-folder-outline"
        >
          {{ tm("form.createInFolder", { folder: folderDisplayName }) }}
        </v-alert>

        <v-form v-model="formValid">
          <v-row class="persona-form-layout">
            <v-col cols="12" md="6" class="persona-basic-col">
              <v-text-field
                v-model="personaForm.persona_id"
                :label="tm('form.personaId')"
                :rules="personaIdRules"
                :disabled="Boolean(activePersonaId)"
                variant="outlined"
                density="comfortable"
                class="mb-4"
              />

              <v-textarea
                v-model="personaForm.system_prompt"
                :label="tm('form.systemPrompt')"
                :hint="tm('form.systemPromptHelp')"
                :rules="systemPromptRules"
                variant="outlined"
                rows="16"
                persistent-hint
                class="mb-4"
              />

              <v-textarea
                v-model="personaForm.custom_error_message"
                :label="tm('form.customErrorMessage')"
                :hint="tm('form.customErrorMessageHelp')"
                variant="outlined"
                rows="4"
                persistent-hint
                clearable
                class="mb-4"
              />

              <v-expansion-panels v-model="promptPanels" multiple class="mb-4">
                <v-expansion-panel value="advanced-prompts">
                  <v-expansion-panel-title>
                    {{ tm("form.advancedPrompts") }}
                  </v-expansion-panel-title>
                  <v-expansion-panel-text>
                    <p class="persona-section-description mb-3">
                      {{ tm("form.advancedPromptsHelp") }}
                    </p>
                    <v-textarea
                      v-model="personaForm.chat_prefix_prompt"
                      :label="tm('form.chatPrefixPrompt')"
                      :hint="tm('form.chatPrefixPromptHelp')"
                      variant="outlined"
                      rows="3"
                      persistent-hint
                      clearable
                      class="mb-3"
                    />
                    <v-textarea
                      v-model="personaForm.postprocess_prompt"
                      :label="tm('form.postprocessPrompt')"
                      :hint="tm('form.postprocessPromptHelp')"
                      variant="outlined"
                      rows="3"
                      persistent-hint
                      clearable
                    />
                  </v-expansion-panel-text>
                </v-expansion-panel>
              </v-expansion-panels>
            </v-col>

            <v-col cols="12" md="6" class="persona-panels-col">
        <v-alert
          v-if="!activePersonaId"
          type="info"
          variant="tonal"
          density="compact"
          class="mb-4"
          icon="mdi-forum-outline"
        >
          {{ tm("form.createThenDialogueHint") }}
        </v-alert>
        <section
          v-if="activePersonaId"
          ref="dialogueCardRef"
          class="persona-dialogue-section mt-4"
        >
          <v-card variant="outlined" class="persona-dialogue-card">
            <div class="persona-dialogue-header">
              <div>
                <h3 class="persona-section-title">
                  <v-icon icon="mdi-forum-outline" size="18" class="mr-1" />
                  {{ tm("dialogue.title") }}
                </h3>
                <p class="persona-section-description">
                  {{ tm("dialogue.description") }}
                </p>
              </div>
              <v-chip size="small" variant="tonal" color="primary">
                {{ dialogueMessages.length }}
              </v-chip>
            </div>
            <v-progress-linear
              v-if="dialogueLoading"
              indeterminate
              color="primary"
              class="mb-2"
            />
            <v-alert
              v-else-if="dialogueError"
              type="error"
              variant="tonal"
              density="compact"
              class="mb-2"
            >
              {{ dialogueError }}
            </v-alert>
            <p
              v-else-if="dialogueMessages.length === 0"
              class="text-medium-emphasis mb-2"
            >
              {{ tm("dialogue.empty") }}
            </p>
            <div
              v-if="dialogueMessages.length > 0"
              class="persona-dialogue-messages mb-3"
            >
              <div
                v-for="(item, index) in dialogueMessages"
                :key="index"
                class="persona-dialogue-message"
                :class="item.role === 'user' ? 'is-user' : 'is-persona'"
              >
                <v-chip
                  size="x-small"
                  variant="tonal"
                  :color="item.role === 'user' ? 'primary' : 'secondary'"
                  class="mr-2"
                >
                  {{
                    item.role === "user"
                      ? tm("dialogue.operator")
                      : tm("dialogue.persona")
                  }}
                </v-chip>
                <span class="text-pre-wrap">{{ item.content }}</span>
              </div>
            </div>
            <div v-if="dialogueObjectives.length > 0" class="mb-3">
              <div class="persona-section-title mb-1">
                {{ tm("dialogue.objectives") }}
              </div>
              <v-list density="compact" class="persona-objectives-list">
                <v-list-item
                  v-for="(objective, index) in dialogueObjectives"
                  :key="index"
                  prepend-icon="mdi-check-circle-outline"
                >
                  <v-list-item-title class="text-body-2">
                    {{
                      typeof objective === "string"
                        ? objective
                        : objective?.text
                    }}
                  </v-list-item-title>
                </v-list-item>
              </v-list>
            </div>
            <v-textarea
              v-model="requirementText"
              :label="tm('dialogue.requirement')"
              variant="outlined"
              density="comfortable"
              rows="2"
              maxlength="4000"
              counter="4000"
              hide-details="auto"
              class="mb-2"
            />
            <div class="d-flex justify-end">
              <v-btn
                color="primary"
                variant="tonal"
                prepend-icon="mdi-send"
                :loading="requirementSaving"
                :disabled="!requirementText.trim()"
                @click="submitRequirement"
              >
                {{ tm("dialogue.send") }}
              </v-btn>
            </div>
          </v-card>
        </section>
              <section class="persona-capabilities-section">
                <h3 class="persona-section-title">
                  {{ tm("form.capabilities") }}
                </h3>
                <p class="persona-section-description">
                  {{ tm("form.capabilitiesHelp") }}
                </p>
                <PersonaCapabilitiesEditor
                  v-model:tools="personaForm.tools"
                  v-model:skills="personaForm.skills"
                  :available-tools="availableTools"
                  :available-skills="availableSkills"
                  :loading-tools="loadingTools"
                  :loading-skills="loadingSkills"
                  :saving="saving ? 'tools' : ''"
                />
              </section>

              <v-expansion-panels
                v-model="expandedPanels"
                multiple
                class="persona-dialogs-panels"
              >
                <v-expansion-panel value="dialogs" elevation="0">
                  <v-expansion-panel-title>
                    <v-icon class="mr-2">mdi-chat</v-icon>
                    {{ tm("form.presetDialogs") }}
                    <v-chip
                      v-if="personaForm.begin_dialogs.length > 0"
                      size="small"
                      color="primary"
                      variant="tonal"
                      class="ml-2"
                    >
                      {{ Math.floor(personaForm.begin_dialogs.length / 2) }}
                    </v-chip>
                  </v-expansion-panel-title>

                  <v-expansion-panel-text>
                    <p class="text-body-2 text-medium-emphasis mb-3">
                      {{ tm("form.presetDialogsHelp") }}
                    </p>

                    <v-textarea
                      v-for="(dialog, index) in personaForm.begin_dialogs"
                      :key="index"
                      v-model="personaForm.begin_dialogs[index]"
                      :label="
                        index % 2 === 0
                          ? tm('form.userMessage')
                          : tm('form.assistantMessage')
                      "
                      :rules="getDialogRules(index)"
                      variant="outlined"
                      rows="2"
                      density="comfortable"
                      class="mb-3"
                    >
                      <template #append>
                        <v-btn
                          icon="mdi-delete"
                          variant="text"
                          size="small"
                          color="error"
                          @click="removeDialog(index)"
                        />
                      </template>
                    </v-textarea>

                    <v-btn
                      color="primary"
                      variant="tonal"
                      prepend-icon="mdi-plus"
                      block
                      @click="addDialogPair"
                    >
                      {{ tm("buttons.addDialogPair") }}
                    </v-btn>
                  </v-expansion-panel-text>
                </v-expansion-panel>
              </v-expansion-panels>
            </v-col>
          </v-row>
        </v-form>

      </v-card-text>

      <v-card-actions class="persona-form-actions">
        <v-btn
          v-if="activePersonaId && activePersonaId !== 'default' && activePersonaId !== defaultPersonaId"
          color="error"
          variant="text"
          :disabled="saving"
          @click="deletePersona"
        >
          {{ tm("buttons.delete") }}
        </v-btn>
        <v-spacer />
        <v-btn color="grey" variant="text" :disabled="saving" @click="closeDialog">
          {{ tm("buttons.cancel") }}
        </v-btn>
        <v-btn
          color="primary"
          variant="tonal"
          :loading="saving"
          :disabled="!formValid"
          @click="savePersona"
        >
          {{ activePersonaId ? tm("buttons.save") : tm("buttons.createAndDialogue") }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from "vue";
import { personaApi, skillApi, toolApi } from "@/api/v1";
import { useModuleI18n } from "@/i18n/composables";
import {
  askForConfirmation as askForConfirmationDialog,
  useConfirmDialog,
} from "@/utils/confirmDialog";
import { resolveErrorMessage } from "@/utils/errorUtils";
import PersonaCapabilitiesEditor from "./PersonaCapabilitiesEditor.vue";

const props = defineProps({
  modelValue: {
    type: Boolean,
    default: false,
  },
  editingPersona: {
    type: Object,
    default: null,
  },
  focusDialogue: {
    type: Boolean,
    default: false,
  },
  defaultPersonaId: {
    type: String,
    default: "",
  },
  currentFolderId: {
    type: String,
    default: null,
  },
  currentFolderName: {
    type: String,
    default: null,
  },
});

const emit = defineEmits([
  "update:modelValue",
  "saved",
  "dialogue-sent",
  "error",
  "deleted",
]);
const { tm } = useModuleI18n("features/persona");
const confirmDialog = useConfirmDialog();

const saving = ref(false);
const formValid = ref(false);
const dialogueCardRef = ref<HTMLElement | null>(null);
const expandedPanels = ref([]);
const promptPanels = ref([]);
const availableTools = ref(null);
const availableSkills = ref(null);
const loadingTools = ref(false);
const loadingSkills = ref(false);
const existingPersonaIds = ref([]);
const requirementText = ref("");
const requirementSaving = ref(false);
const activePersonaId = ref(null);
let formSession = 0;
let dialogueRequestSeq = 0;
const dialogueLoading = ref(false);
const dialogueError = ref("");
const dialogueMessages = ref([]);
const dialogueObjectives = ref([]);
const personaForm = reactive({
  persona_id: "",
  system_prompt: "",
  custom_error_message: "",
  chat_prefix_prompt: "",
  postprocess_prompt: "",
  begin_dialogs: [],
  tools: null,
  skills: null,
  folder_id: null,
});

const showDialog = computed({
  get: () => props.modelValue,
  set: (value) => emit("update:modelValue", value),
});
const folderDisplayName = computed(
  () =>
    props.currentFolderName || props.currentFolderId || tm("form.rootFolder"),
);
const personaIdRules = computed(() => [
  (value) => Boolean(value) || tm("validation.required"),
  (value) =>
    (value && value.length >= 1) || tm("validation.minLength", { min: 1 }),
  (value) =>
    props.editingPersona?.persona_id === value ||
    !existingPersonaIds.value.includes(value) ||
    tm("validation.personaIdExists"),
]);
const systemPromptRules = computed(() => [
  (value) =>
    !value || value.trim().length === 0 || value.trim().length >= 10 ||
    tm("validation.minLength", { min: 10 }),
]);

function initializeForm(persona = null) {
  Object.assign(personaForm, {
    persona_id: persona?.persona_id || "",
    system_prompt:
      persona?.system_prompt_override ?? persona?.system_prompt ?? "",
    custom_error_message: persona?.custom_error_message || "",
    chat_prefix_prompt: persona?.chat_prefix_prompt || "",
    postprocess_prompt: persona?.postprocess_prompt || "",
    begin_dialogs: [...(persona?.begin_dialogs || [])],
    tools:
      persona?.tools === null || !persona ? null : [...(persona.tools || [])],
    skills:
      persona?.skills === null || !persona ? null : [...(persona.skills || [])],
    folder_id: persona?.folder_id ?? props.currentFolderId,
  });
  expandedPanels.value = [];
}

function closeDialog() {
  showDialog.value = false;
}

async function loadTools() {
  loadingTools.value = true;
  try {
    const response = await toolApi.list();
    if (response.data?.status === "ok") {
      availableTools.value = response.data?.data || [];
    } else {
      availableTools.value = null;
      emit("error", response.data?.message || tm("messages.loadToolsError"));
    }
  } catch (error) {
    availableTools.value = null;
    emit("error", resolveErrorMessage(error, tm("messages.loadToolsError")));
  } finally {
    loadingTools.value = false;
  }
}

async function loadSkills() {
  loadingSkills.value = true;
  try {
    const response = await skillApi.list();
    if (response.data?.status === "ok") {
      const payload = response.data?.data || [];
      const skills = Array.isArray(payload) ? payload : payload.skills || [];
      availableSkills.value = skills;
    } else {
      availableSkills.value = null;
      emit("error", response.data?.message || tm("messages.loadSkillsError"));
    }
  } catch (error) {
    availableSkills.value = null;
    emit("error", resolveErrorMessage(error, tm("messages.loadSkillsError")));
  } finally {
    loadingSkills.value = false;
  }
}

async function loadExistingPersonaIds() {
  try {
    const response = await personaApi.list();
    existingPersonaIds.value =
      response.data?.status === "ok"
        ? (response.data?.data || []).map((persona) => persona.persona_id)
        : [];
  } catch {
    existingPersonaIds.value = [];
  }
}

async function savePersona() {
  if (!formValid.value) {
    return;
  }
  for (let index = 0; index < personaForm.begin_dialogs.length; index += 1) {
    if (!personaForm.begin_dialogs[index]?.trim()) {
      const dialogType =
        index % 2 === 0 ? tm("form.userMessage") : tm("form.assistantMessage");
      emit("error", tm("validation.dialogRequired", { type: dialogType }));
      return;
    }
  }

  saving.value = true;
  const session = formSession;
  const trimmedPersonaId = String(personaForm.persona_id || "").trim();
  personaForm.persona_id = trimmedPersonaId;
  const payload = {
    ...personaForm,
    persona_id: activePersonaId.value || trimmedPersonaId,
    begin_dialogs: [...personaForm.begin_dialogs],
    tools: personaForm.tools === null ? null : [...personaForm.tools],
    skills: personaForm.skills === null ? null : [...personaForm.skills],
  };
  const wasCreating = !activePersonaId.value;
  try {
    const response = activePersonaId.value
      ? await personaApi.update(activePersonaId.value, payload)
      : await personaApi.create(payload);
    if (session !== formSession || !props.modelValue) {
      // Server may have created/updated the persona even though the dialog was
      // closed mid-flight. Refresh listeners without showing a stale toast.
      if (response.data?.status === "ok") {
        const stale = response.data?.data;
        const stalePersona = stale?.persona ?? stale;
        const staleId =
          (typeof stalePersona === "string"
            ? stalePersona
            : stalePersona?.persona_id) || payload.persona_id;
        window.dispatchEvent(
          new CustomEvent("astrbot:persona-saved", {
            detail: { persona_id: staleId, created: wasCreating, stale: true },
          }),
        );
      }
      return;
    }
    if (response.data?.status === "ok") {
      if (wasCreating) {
        const created = response.data?.data;
        const createdPersona = created?.persona ?? created;
        const createdId =
          (typeof createdPersona === "string"
            ? createdPersona
            : createdPersona?.persona_id) || trimmedPersonaId;
        activePersonaId.value = createdId;
        emit("saved", response.data?.message || tm("messages.saveSuccess"), {
          created: true,
          persona_id: createdId,
        });
        window.dispatchEvent(new CustomEvent("astrbot:persona-saved"));
        await syncDialogue({ persona_id: createdId });
      } else {
        emit("saved", response.data?.message || tm("messages.saveSuccess"));
        window.dispatchEvent(new CustomEvent("astrbot:persona-saved"));
        closeDialog();
      }
    } else {
      emit("error", response.data?.message || tm("messages.saveError"));
    }
  } catch (error) {
    if (session === formSession && props.modelValue) {
      emit("error", resolveErrorMessage(error, tm("messages.saveError")));
    }
  } finally {
    saving.value = false;
  }
}

async function deletePersona() {
  if (!activePersonaId.value) {
    return;
  }
  if (
    !(await askForConfirmationDialog(
      tm("messages.deleteConfirm", { id: activePersonaId.value }),
      confirmDialog,
    ))
  ) {
    return;
  }

  saving.value = true;
  try {
    const response = await personaApi.delete(activePersonaId.value);
    if (response.data?.status === "ok") {
      emit("deleted", response.data?.message || tm("messages.deleteSuccess"));
      closeDialog();
    } else {
      emit("error", response.data?.message || tm("messages.deleteError"));
    }
  } catch (error) {
    emit("error", resolveErrorMessage(error, tm("messages.deleteError")));
  } finally {
    saving.value = false;
  }
}

function addDialogPair() {
  personaForm.begin_dialogs.push("", "");
  if (!expandedPanels.value.includes("dialogs")) {
    expandedPanels.value.push("dialogs");
  }
}

function removeDialog(index) {
  personaForm.begin_dialogs.splice(index % 2 === 0 ? index : index - 1, 2);
}

function getDialogRules(index) {
  const dialogType =
    index % 2 === 0 ? tm("form.userMessage") : tm("form.assistantMessage");
  return [
    (value) =>
      Boolean(value) || tm("validation.dialogRequired", { type: dialogType }),
    (value) =>
      Boolean(value?.trim()) ||
      tm("validation.dialogRequired", { type: dialogType }),
  ];
}

let dialoguePersonaId = null;

watch(
  [() => props.modelValue, () => props.editingPersona],
  ([open, persona]) => {
    formSession += 1;
    if (!open) {
      dialogueRequestSeq += 1;
      requirementText.value = "";
      activePersonaId.value = null;
      dialoguePersonaId = null;
      dialogueLoading.value = false;
      dialogueError.value = "";
      return;
    }
    activePersonaId.value = persona?.persona_id || null;
    initializeForm(persona);
    syncDialogue(persona);
    if (props.focusDialogue && activePersonaId.value) {
      nextTick(() => {
        requestAnimationFrame(() =>
          dialogueCardRef.value?.scrollIntoView({ block: "start" }),
        );
      });
      window.setTimeout(() => {
        if (props.modelValue && activePersonaId.value) {
          dialogueCardRef.value?.scrollIntoView({ block: "start" });
        }
      }, 320);
    }
    if (!persona) {
      loadExistingPersonaIds();
    }
    loadTools();
    loadSkills();
  },
  { immediate: true },
);

async function syncDialogue(persona) {
  const requestSeq = ++dialogueRequestSeq;
  const nextId = persona?.persona_id || activePersonaId.value || null;
  if (nextId !== dialoguePersonaId) {
    dialoguePersonaId = nextId;
    requirementText.value = "";
  }
  dialogueMessages.value = Array.isArray(persona?.messages)
    ? persona.messages
    : [];
  dialogueObjectives.value = Array.isArray(persona?.objectives)
    ? persona.objectives
    : [];
  dialogueError.value = "";
  if (!nextId) {
    dialogueLoading.value = false;
    return;
  }
  const personaId = nextId;
  dialogueLoading.value = true;
  try {
    const response = await personaApi.get(personaId);
    const data = response.data?.data;
    if (
      requestSeq === dialogueRequestSeq &&
      data &&
      props.modelValue &&
      activePersonaId.value === personaId
    ) {
      dialogueMessages.value = data.messages || [];
      dialogueObjectives.value = data.objectives || [];
    }
  } catch (error) {
    if (
      requestSeq === dialogueRequestSeq &&
      props.modelValue &&
      activePersonaId.value === personaId
    ) {
      dialogueError.value =
        resolveErrorMessage(error, tm("messages.loadError"));
      emit("error", dialogueError.value);
    }
  } finally {
    if (requestSeq === dialogueRequestSeq) {
      dialogueLoading.value = false;
    }
  }
}

async function submitRequirement() {
  const personaId = activePersonaId.value;
  const text = requirementText.value.trim();
  if (!personaId || !text) {
    return;
  }
  const requestSeq = ++dialogueRequestSeq;
  requirementSaving.value = true;
  try {
    const response = await personaApi.addRequirement(personaId, text);
    if (
      requestSeq !== dialogueRequestSeq ||
      !props.modelValue ||
      activePersonaId.value !== personaId
    ) {
      return;
    }
    const data = response.data?.data;
    if (response.data?.status === "ok" && data) {
      dialogueMessages.value = data.messages || [];
      dialogueObjectives.value = data.objectives || [];
      dialogueError.value = "";
      requirementText.value = "";
      dialogueLoading.value = false;
      emit("dialogue-sent", response.data?.message || tm("dialogue.sent"));
      window.dispatchEvent(new CustomEvent("astrbot:persona-saved"));
    } else {
      emit("error", response.data?.message || tm("dialogue.failed"));
    }
  } catch (error) {
    emit("error", resolveErrorMessage(error, tm("dialogue.failed")));
  } finally {
    requirementSaving.value = false;
    if (requestSeq === dialogueRequestSeq) {
      dialogueLoading.value = false;
    }
  }
}
</script>

<style scoped>
.persona-form-card {
  overflow: hidden;
  border-radius: 12px;
}

.persona-form-content {
  max-height: min(82vh, 860px);
  overflow-y: auto;
}

.persona-form-actions {
  position: sticky;
  z-index: 2;
  bottom: 0;
  border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background: rgb(var(--v-theme-surface));
}

.persona-form-layout {
  align-items: flex-start;
}

.persona-capabilities-section {
  min-width: 0;
}

.persona-panels-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.persona-section-title {
  margin-bottom: 4px;
  font-size: 1rem;
  font-weight: 600;
  line-height: 1.5;
}

.persona-section-description {
  margin-bottom: 12px;
  color: rgb(var(--v-theme-on-surface));
  font-size: 0.82rem;
  opacity: 0.65;
}

.persona-dialogs-panels :deep(.v-expansion-panel) {
  overflow: hidden;
  border: 1px solid rgba(var(--v-theme-on-surface), 0.12);
  border-radius: 8px !important;
  box-shadow: none !important;
}

.persona-dialogs-panels :deep(.v-expansion-panel-title) {
  min-height: 48px;
  padding: 4px 16px;
  font-size: 0.9rem;
  font-weight: 600;
}

.persona-dialogs-panels :deep(.v-expansion-panel-text__wrapper) {
  padding: 16px;
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.12);
}

@media (max-width: 600px) {
  .persona-form-card-mobile {
    border-radius: 0;
  }

  .persona-form-content {
    max-height: calc(100vh - 128px);
    padding: 16px !important;
  }

  .persona-basic-col,
  .persona-panels-col {
    padding-top: 0 !important;
  }

  .persona-form-actions {
    padding: 12px 16px !important;
    gap: 8px;
  }

  .persona-form-actions .v-btn {
    min-width: 0;
  }
}

.persona-dialogue-card {
  padding: 16px;
  border-radius: 8px;
}

.persona-dialogue-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.persona-dialogue-messages {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 300px;
  overflow-y: auto;
}

.persona-dialogue-message {
  padding: 8px 12px;
  border-radius: 8px;
  background: rgba(var(--v-theme-on-surface), 0.04);
}

.persona-dialogue-message.is-user {
  background: rgba(var(--v-theme-primary), 0.08);
}

.persona-dialogue-message.is-persona {
  background: rgba(var(--v-theme-secondary), 0.08);
}

.persona-objectives-list {
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 8px;
}
</style>
