import { apiGet, apiPatch, apiPost } from "@/services/api";

export function connectRepository(payload) {
  return apiPost("/repositories/connect", payload);
}

export function listRepositories(page = 1, pageSize = 20) {
  return apiGet(`/repositories?page=${page}&page_size=${pageSize}`);
}

export function getRepository(repoId) {
  return apiGet(`/repositories/${encodeURIComponent(repoId)}`);
}

export function listBranches(repoId) {
  return apiGet(`/repositories/${encodeURIComponent(repoId)}/branches`);
}

export function updateBranch(repoId, branch) {
  return apiPatch(`/repositories/${encodeURIComponent(repoId)}/branch`, { branch });
}

export function triggerIndex(repoId, options) {
  return apiPost(`/repositories/${encodeURIComponent(repoId)}/index`, options ?? {});
}

export function getRepositoryStatus(repoId) {
  return apiGet(`/repositories/${encodeURIComponent(repoId)}/status`);
}

export function listIndexedFiles(repoId, language) {
  const params = language ? `?language=${encodeURIComponent(language)}` : "";
  return apiGet(`/repositories/${encodeURIComponent(repoId)}/files${params}`);
}

export function getIndexedFileContent(repoId, filePath) {
  return apiGet(
    `/repositories/${encodeURIComponent(repoId)}/files/content?path=${encodeURIComponent(filePath)}`,
  );
}

export function explainRepository(repoId, force = false) {
  return apiPost(`/repositories/${encodeURIComponent(repoId)}/explain`, { force });
}

export function getRepositoryExplanation(repoId) {
  return apiGet(`/repositories/${encodeURIComponent(repoId)}/explanation`);
}
