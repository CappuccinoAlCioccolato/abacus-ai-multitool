"""
REST API wrapper for Abacus.AI.

Uses only the requests library — no AbacusAI SDK.
All calls use the apiKey header, not a query parameter.
Retry logic: exponential backoff on HTTP 429 and 503.
"""

import time
import logging
import requests

logger = logging.getLogger(__name__)

BASE_URL = "https://api.abacus.ai/api/v0"
DEFAULT_DELAY = 0.35  # seconds between calls to avoid throttling
MAX_RETRIES = 5


class AbacusClient:
    def __init__(self, api_key: str, delay: float = DEFAULT_DELAY):
        self._session = requests.Session()
        self._session.headers.update({
            "apiKey": api_key,
            "Content-Type": "application/json",
        })
        self.delay = delay

    def _post(self, endpoint: str, payload: dict | None = None) -> dict:
        """POST request with retry on 429/503."""
        url = f"{BASE_URL}/{endpoint.lstrip('/')}"
        backoff = 1.0
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = self._session.post(url, json=payload or {}, timeout=30)
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    raise
                logger.warning("Network error (attempt %d/%d): %s", attempt, MAX_RETRIES, exc)
                time.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code in (429, 503):
                wait = backoff * 2
                logger.warning(
                    "HTTP %d on %s (attempt %d/%d) — retrying in %.1fs",
                    resp.status_code, endpoint, attempt, MAX_RETRIES, wait,
                )
                time.sleep(wait)
                backoff *= 2
                continue

            resp.raise_for_status()
            time.sleep(self.delay)
            return resp.json()

        raise RuntimeError(f"All {MAX_RETRIES} retries exhausted for {endpoint}")

    def _get(self, endpoint: str, params: dict | None = None) -> dict:
        """GET request with retry on 429/503."""
        url = f"{BASE_URL}/{endpoint.lstrip('/')}"
        backoff = 1.0
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = self._session.get(url, params=params, timeout=30)
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    raise
                logger.warning("Network error (attempt %d/%d): %s", attempt, MAX_RETRIES, exc)
                time.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code in (429, 503):
                wait = backoff * 2
                logger.warning(
                    "HTTP %d on %s (attempt %d/%d) — retrying in %.1fs",
                    resp.status_code, endpoint, attempt, MAX_RETRIES, wait,
                )
                time.sleep(wait)
                backoff *= 2
                continue

            resp.raise_for_status()
            time.sleep(self.delay)
            return resp.json()

        raise RuntimeError(f"All {MAX_RETRIES} retries exhausted for {endpoint}")

    def _get_binary(self, url: str) -> bytes:
        """Download raw bytes from an arbitrary URL (no auth)."""
        backoff = 1.0
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = requests.get(url, timeout=60)
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    raise
                time.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code in (429, 503):
                time.sleep(backoff * 2)
                backoff *= 2
                continue

            resp.raise_for_status()
            return resp.content

        raise RuntimeError(f"All {MAX_RETRIES} retries exhausted for {url}")

    # ------------------------------------------------------------------ #
    # Conversations                                                        #
    # ------------------------------------------------------------------ #

    def list_deployment_conversations(
        self, deployment_id: str, chatllm_project_id: str | None = None
    ) -> list[dict]:
        params: dict = {"deploymentId": deployment_id}
        if chatllm_project_id:
            params["chatllmProjectId"] = chatllm_project_id
        data = self._get("listDeploymentConversations", params)
        return data.get("result", [])

    def get_deployment_conversation(self, conversation_id: str) -> dict:
        data = self._get(
            "getDeploymentConversation",
            {"deploymentConversationId": conversation_id},
        )
        return data.get("result", data)

    # ------------------------------------------------------------------ #
    # ML Platform — Projects & Deployments                                #
    # ------------------------------------------------------------------ #

    def list_projects(self) -> list[dict]:
        """List all ML platform projects accessible with this API key."""
        data = self._get("listProjects")
        return data.get("result", [])

    def list_deployments(self, project_id: str) -> list[dict]:
        """List all deployments for a given ML platform project."""
        data = self._get("listDeployments", {"projectId": project_id})
        return data.get("result", [])

    # ------------------------------------------------------------------ #
    # Connectors                                                          #
    # ------------------------------------------------------------------ #

    def list_application_connectors(self) -> list[dict]:
        return self._get("listApplicationConnectors").get("result", [])

    def list_database_connectors(self) -> list[dict]:
        return self._get("listDatabaseConnectors").get("result", [])

    def list_file_connectors(self) -> list[dict]:
        return self._get("listFileConnectors").get("result", [])

    def list_streaming_connectors(self) -> list[dict]:
        return self._get("listStreamingConnectors").get("result", [])

    def delete_application_connector(self, connector_id: str) -> dict:
        return self._post("deleteApplicationConnector", {"applicationConnectorId": connector_id}).get("result", {})

    def delete_database_connector(self, connector_id: str) -> dict:
        return self._post("deleteDatabaseConnector", {"databaseConnectorId": connector_id}).get("result", {})

    def delete_file_connector(self, bucket: str) -> dict:
        return self._post("deleteFileConnector", {"bucket": bucket}).get("result", {})

    def delete_streaming_connector(self, connector_id: str) -> dict:
        return self._post("deleteStreamingConnector", {"streamingConnectorId": connector_id}).get("result", {})

    # ------------------------------------------------------------------ #
    # ML Platform — delete                                                #
    # ------------------------------------------------------------------ #

    def delete_project(self, project_id: str) -> dict:
        return self._post("deleteProject", {"projectId": project_id}).get("result", {})

    def delete_deployment(self, deployment_id: str) -> dict:
        return self._post("deleteDeployment", {"deploymentId": deployment_id}).get("result", {})

    def delete_model(self, model_id: str) -> dict:
        return self._post("deleteModel", {"modelId": model_id}).get("result", {})

    def delete_feature_group(self, feature_group_id: str) -> dict:
        return self._post("deleteFeatureGroup", {"featureGroupId": feature_group_id}).get("result", {})

    def delete_external_application(self, app_id: str) -> dict:
        return self._post("deleteExternalApplication", {"externalApplicationId": app_id}).get("result", {})

    def list_external_applications(self) -> list[dict]:
        return self._get("listExternalApplications").get("result", [])

    def list_models(self, project_id: str) -> list[dict]:
        return self._get("listModels", {"projectId": project_id}).get("result", [])

    def list_feature_groups(self, project_id: str) -> list[dict]:
        return self._get("listFeatureGroups", {"projectId": project_id}).get("result", [])

    # ------------------------------------------------------------------ #
    # Account                                                             #
    # ------------------------------------------------------------------ #

    def get_user(self) -> dict:
        """Return basic account info (name, email, createdAt)."""
        data = self._get("getUser")
        return data.get("result", data)

    def delete_deployment_conversation(self, conversation_id: str) -> dict:
        """Delete a single deployment conversation by ID."""
        data = self._post(
            "deleteDeploymentConversation",
            {"deploymentConversationId": conversation_id},
        )
        return data.get("result", data)

    # ------------------------------------------------------------------ #
    # Attachments — user uploads (docstore)                               #
    # ------------------------------------------------------------------ #

    def get_docstore_document(self, doc_id: str) -> bytes:
        """Download a user-uploaded file by its docId (e.g. predict-XXXX)."""
        url = f"{BASE_URL}/getDocstoreDocument"
        backoff = 1.0
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = self._session.get(
                    url, params={"docId": doc_id}, timeout=60
                )
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    raise
                time.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code in (429, 503):
                time.sleep(backoff * 2)
                backoff *= 2
                continue

            resp.raise_for_status()
            time.sleep(self.delay)
            return resp.content

        raise RuntimeError(f"All {MAX_RETRIES} retries exhausted for docId {doc_id}")

    # ------------------------------------------------------------------ #
    # Attachments — AI generated (direct CDN URL)                         #
    # ------------------------------------------------------------------ #

    def download_url(self, url: str) -> bytes:
        """Download an AI-generated attachment from cdn.abacus.ai (no auth)."""
        return self._get_binary(url)
