import type { HeadersInit } from "./types";

export interface RepoSummary {
  id: string;
  name: string;
}

export class ApiClient {
  private readonly baseUrl: string;

  constructor(baseUrl: string) {
    this.baseUrl = baseUrl;
  }

  async fetchSummary(repoId: string): Promise<RepoSummary> {
    const response = await fetch(`${this.baseUrl}/repos/${repoId}`);
    return (await response.json()) as RepoSummary;
  }
}

export const buildAuthHeader = (token: string): HeadersInit => ({
  Authorization: `Bearer ${token}`,
});
