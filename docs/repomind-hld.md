# RepoMind — High-Level Design (HLD)

**Version:** 1.0  
**Status:** MVP Design  
**Project Type:** Repository-aware Engineering Memory System

---

## 1. Problem Statement

AI coding assistants can inspect repositories, search code, read documentation, and answer questions about the current codebase.

However, important engineering context is often distributed across:

- Pull requests and code reviews.
- Issue discussions and incident reports.
- Architectural decisions and their rationale.
- Developer explanations and implementation notes.
- Previous debugging sessions.
- Known regressions, workarounds, and rejected approaches.

This context is not always present in the repository's current files.

A coding assistant may understand **what the code does now** but lack reliable evidence about:

- Why a particular implementation decision was made.
- What previously failed.
- Which constraints must not be violated.
- What alternatives were rejected.
- What other services or components depend on the implementation.

RepoMind captures verified engineering knowledge over time and makes relevant parts available to coding agents when needed.

### Product Goal

Build a shared, repository-scoped engineering memory layer that:

1. Captures useful engineering knowledge from development activity.
2. Stores knowledge with provenance, scope, confidence, and lifecycle metadata.
3. Retrieves task-relevant knowledge when required.
4. Exposes memory to coding assistants through a standard interface such as MCP.
5. Updates or invalidates memories when subsequent engineering work changes existing decisions.

RepoMind complements coding assistants. It does not replace their repository search, code understanding, or implementation capabilities.

---

## 2. Example: Why RepoMind Matters

Consider a developer working on a payment service.

1. A production issue occurs because a retry path sends duplicate payment requests.
2. The team fixes it by introducing an idempotency key.
3. The team documents an important constraint: retries must reuse the original idempotency key.
4. The fix is merged, but the rationale is distributed across a PR discussion, an incident report, and code.
5. Three weeks later, another developer asks a coding assistant to improve retry handling.
6. The coding assistant can inspect the current implementation, but it may not discover the complete incident history or the reason the constraint exists.
7. RepoMind retrieves the verified decision and its source references.
8. The coding assistant receives the constraint before proposing a change.

The value is not that the coding assistant cannot read the code.

The value is that RepoMind makes important historical context discoverable, traceable, and reusable across tasks and developers.

---

## 3. Scope

### 3.1 MVP Scope

- One or more Git repositories, each with an isolated memory namespace.
- Manual memory creation and ingestion from selected engineering artifacts.
- Candidate memory extraction from explicitly supplied development context.
- Human review or verification before high-impact memories become trusted.
- Hybrid retrieval using metadata filters and semantic search.
- Memory lifecycle management.
- MCP server exposing search and retrieval tools to compatible coding assistants.
- Basic evaluation of retrieval quality and memory usefulness.
- Source provenance for every stored memory.

### 3.2 Out of Scope for MVP

- Autonomous code changes or pull-request creation.
- Replacing IDE/code search or repository indexing.
- Capturing every developer action or terminal command.
- Treating every LLM-generated summary as a verified fact.
- Building a complete enterprise knowledge graph.
- Integrating every project-management and source-control platform on day one.
- Automatically sharing personal notes across repositories or organizations.

---

## 4. Design Principles

1. **Repository-scoped by default:** Memories belong to a repository and optionally to a module, service, or component.
2. **Evidence over summaries:** Each memory should point to its original source.
3. **Selective retrieval:** Do not inject the entire memory store into every prompt.
4. **Human-verifiable:** High-impact architectural and operational decisions should be reviewable.
5. **Temporal awareness:** Old decisions can become stale; newer evidence may supersede them.
6. **Least privilege:** Developers and agents can retrieve only memories they are authorized to access.
7. **Assistant-independent:** The memory layer should work with multiple coding assistants through standard interfaces.
8. **Incremental development:** Start with useful retrieval and trustworthy memory records before adding complex graph reasoning.

---

## 5. High-Level Architecture

```mermaid
flowchart TB
    subgraph Sources["Engineering Knowledge Sources"]
        DEV["Developer / Coding Session"]
        GIT["Git Repository"]
        PR["Pull Requests and Reviews"]
        ISSUES["Issues / Incident Reports"]
        DOCS["Design Documents / Runbooks"]
    end

    subgraph Ingestion["Ingestion and Memory Creation"]
        COLLECT["Ingestion API / Connectors"]
        EXTRACT["Candidate Memory Extraction"]
        VALIDATE["Validation / Deduplication / Review"]
        ENRICH["Metadata and Provenance Enrichment"]
    end

    subgraph Store["RepoMind Memory Platform"]
        API["Memory API"]
        DB[("PostgreSQL: Memories / Metadata / ACLs")]
        VEC[("Vector Index")]
    end

    subgraph Retrieval["Context Retrieval"]
        MCP["MCP Server"]
        FILTER["Repository / Scope / Permission Filters"]
        HYBRID["Hybrid Retrieval and Reranking"]
        FORMAT["Context Formatter"]
    end

    subgraph Consumers["Coding Assistants"]
        CC["Claude Code"]
        CURSOR["Cursor"]
        CODEX["Other MCP-compatible Agents"]
    end

    DEV --> COLLECT
    GIT --> COLLECT
    PR --> COLLECT
    ISSUES --> COLLECT
    DOCS --> COLLECT

    COLLECT --> EXTRACT
    EXTRACT --> VALIDATE
    VALIDATE --> ENRICH
    ENRICH --> API

    API --> DB
    API --> VEC

    CC <--> MCP
    CURSOR <--> MCP
    CODEX <--> MCP

    MCP --> API
    API --> FILTER
    FILTER --> HYBRID
    HYBRID --> FORMAT
    FORMAT --> MCP
```

### 5.1 Component Responsibilities

| Component           | Responsibility                                                                                    |
| ------------------- | ------------------------------------------------------------------------------------------------- |
| Ingestion API       | Accepts engineering events, documents, notes, and repository metadata.                            |
| Candidate Extractor | Converts source material into candidate decisions, constraints, incidents, patterns, and lessons. |
| Validator           | Checks required fields, source references, duplicates, and confidence. Supports human review.     |
| Memory API          | Creates, reads, updates, supersedes, and searches memories.                                       |
| PostgreSQL          | Stores canonical memory records, metadata, access controls, and lifecycle state.                  |
| Vector Index        | Supports semantic similarity retrieval. Can use pgvector in the MVP.                              |
| MCP Server          | Exposes memory search and retrieval tools to coding assistants.                                   |
| Retrieval Pipeline  | Applies authorization and scope filters, performs hybrid search, reranks, and formats results.    |

---

## 6. Memory Data Model

A memory is a small, independently retrievable engineering knowledge record.

### 6.1 Suggested Schema

```json
{
  "memory_id": "mem_01",
  "repository_id": "payments-service",
  "title": "Retry requests must reuse the original idempotency key",
  "content": "The payment retry path must reuse the idempotency key from the original request. Generating a new key on retry can create duplicate payment operations.",
  "memory_type": "constraint",
  "scope": {
    "service": "payments",
    "module": "retry",
    "paths": ["src/payments/retry/**"]
  },
  "source_refs": [
    {
      "type": "pull_request",
      "url": "https://example.com/org/repo/pull/123",
      "commit_sha": "abc123"
    },
    {
      "type": "incident",
      "url": "https://example.com/incidents/456"
    }
  ],
  "created_at": "2026-12-01T10:00:00Z",
  "updated_at": "2026-12-01T10:00:00Z",
  "created_by": "developer_or_ingestion_job",
  "confidence": 0.96,
  "status": "active",
  "supersedes": null,
  "tags": ["payments", "retry", "idempotency"]
}
```

### 6.2 Memory Types

| Type                    | Description                                                 |
| ----------------------- | ----------------------------------------------------------- |
| `decision`              | Architectural or implementation decision and its rationale. |
| `constraint`            | A rule future changes must preserve.                        |
| `incident`              | A failure, its cause, and its resolution.                   |
| `pattern`               | A reusable implementation pattern.                          |
| `pitfall`               | A known failure mode or approach to avoid.                  |
| `dependency`            | A relevant relationship or compatibility requirement.       |
| `operational_knowledge` | Deployment, debugging, or runtime information.              |

### 6.3 Important Metadata

- Repository and organization scope.
- Service, module, and file-path scope.
- Source references and commit identifiers.
- Author or ingestion source.
- Confidence and verification status.
- Creation and update timestamps.
- Lifecycle status.
- Supersession relationship.
- Access-control metadata.

The canonical record should live in a relational database.

Embeddings are an index for retrieval, not the source of truth.

---

## 7. Memory Ingestion Flow

```mermaid
flowchart TD
    A["Receive Source Artifact or Developer Note"]
    B["Normalize Content"]
    C["Extract Candidate Engineering Memories"]
    D["Validate Schema and Source References"]
    E{"Duplicate or Conflicting Memory?"}
    F["Link to Existing Memory / Update Evidence"]
    G["Mark for Review"]
    H{"Requires Human Verification?"}
    I["Review and Approve"]
    J["Apply Confidence and Policy Checks"]
    K["Persist Canonical Memory"]
    L["Keep Pending; Do Not Expose as Trusted"]
    M["Generate Embedding and Update Retrieval Index"]

    A --> B --> C --> D --> E
    E -->|Duplicate| F
    E -->|Conflict| G
    E -->|No Conflict| H
    H -->|Yes| I
    H -->|No| J
    I --> K
    J --> K
    F --> K
    G --> L
    K --> M
```

### 7.1 Ingestion Rules

- Store source references alongside extracted content.
- Do not silently promote uncertain LLM-generated claims to trusted memories.
- Deduplicate using normalized text, source identity, scope, and semantic similarity.
- If two memories conflict, preserve both pieces of evidence and mark the conflict for resolution.
- Keep raw source artifacts optional.
- Avoid copying sensitive content unnecessarily.
- Re-index embeddings when canonical memory content changes.

### 7.2 MVP Ingestion Approach

Start with:

1. A controlled ingestion API.
2. Manually supplied engineering artifacts.
3. Candidate memory extraction using an LLM.
4. Validation and approval.
5. Persistence and indexing.

Add Git and pull-request webhooks only after the memory schema and retrieval behavior are stable.

---

## 8. Retrieval Architecture

A coding assistant should retrieve memory when relevant to the current task, rather than loading the entire memory store at session start.

### 8.1 Retrieval Flow

```mermaid
sequenceDiagram
    participant User
    participant Agent as Coding Assistant
    participant MCP as RepoMind MCP
    participant API as Memory API
    participant DB as PostgreSQL / Vector Index

    User->>Agent: Improve payment retry handling
    Agent->>MCP: search_memories(query, repository, scope)
    MCP->>API: Authorized search request
    API->>DB: Apply ACL and metadata filters
    DB-->>API: Candidate memories
    API->>API: Hybrid scoring and reranking
    API-->>MCP: Relevant memories with provenance
    MCP-->>Agent: Compact engineering context
    Agent-->>User: Proposed approach grounded in code and prior decisions
```

### 8.2 Retrieval Stages

1. **Identify repository:** Derive repository identity from configured workspace or MCP client context.
2. **Apply authorization:** Verify that the caller can access the repository and requested memory scope.
3. **Filter:** Narrow results using repository, service, module, path, memory type, and active status.
4. **Retrieve:** Combine lexical search and vector similarity.
5. **Rerank:** Prioritize relevance, confidence, freshness, and source quality.
6. **Return:** Provide a small set of memories with source links and lifecycle status.
7. **Use:** The coding assistant considers retrieved context alongside current repository evidence.

### 8.3 Example MCP Tools

| Tool                      | Purpose                                                                |
| ------------------------- | ---------------------------------------------------------------------- |
| `search_memories`         | Search relevant memories using a query and repository scope.           |
| `get_memory`              | Retrieve a memory by ID with full metadata and sources.                |
| `get_related_memories`    | Retrieve related decisions, incidents, or constraints.                 |
| `submit_memory_candidate` | Submit a candidate memory for validation or review.                    |
| `report_memory_feedback`  | Report whether a memory was useful, irrelevant, stale, or conflicting. |

Keep the tool surface small in the MVP.

Avoid giving coding agents unrestricted memory-write permissions.

---

## 9. Cross-Developer and Cross-Machine Memory Sharing

### 9.1 Where Are Memories Stored?

Memories are stored in a central RepoMind service, not only on a developer's local machine.

Example:

- Developer A works on `payments-service` from a Windows laptop.
- A useful engineering constraint is captured and stored in the central RepoMind database.
- Developer B works on the same repository from a Linux workstation.
- Developer B's coding assistant connects to the same RepoMind instance through MCP.
- After authorization, it can retrieve the shared memory.

```mermaid
flowchart TB
    A["Developer A Laptop"]
    B["Developer B Workstation"]
    C["CI / Ingestion Connector"]

    MCA["MCP Client A"]
    MCB["MCP Client B"]

    API["Central RepoMind API"]

    DB[("Shared Memory Database")]
    V[("Vector Index")]

    A --> MCA
    B --> MCB
    C --> API

    MCA --> API
    MCB --> API

    API --> DB
    API --> V
```

### 9.2 Repository-Level Sharing Model

| Memory Scope   | Visibility                                                 |
| -------------- | ---------------------------------------------------------- |
| Personal draft | Only its creator until submitted or shared.                |
| Repository     | Authorized developers working on that repository.          |
| Organization   | Authorized users across explicitly permitted repositories. |
| Public         | Not supported by default.                                  |

### 9.3 Important Distinction

A shared database does not mean every developer can access every memory.

Access is enforced by repository and organization permissions.

Local IDE configuration identifies the RepoMind endpoint and repository. The central service enforces authorization.

For a local-only prototype, a developer can run RepoMind locally.

That validates the workflow but does not provide cross-machine sharing until the service and database are deployed centrally.

---

## 10. MCP Integration

MCP is the interface between RepoMind and compatible coding assistants.

### 10.1 Why MCP?

- Avoid coupling the memory backend to one coding assistant.
- Expose a stable set of tools.
- Allow multiple clients to use the same memory service.
- Keep ingestion, storage, permissions, and retrieval independent of the IDE.

### 10.2 Example Interaction

The coding assistant receives a task and calls:

```json
{
  "tool": "search_memories",
  "arguments": {
    "repository_id": "payments-service",
    "query": "payment retry idempotency constraints",
    "scope": {
      "paths": ["src/payments/retry/**"]
    },
    "limit": 5
  }
}
```

RepoMind returns a concise result containing:

- Memory title and content.
- Memory type.
- Confidence.
- Verification status.
- Lifecycle status.
- Source references.

MCP does not itself create historical knowledge.

It transports requests and responses. RepoMind's ingestion and retrieval quality determine whether the returned context is useful.

---

## 11. Technology Choices

| Layer           | MVP Choice                            | Rationale / Trade-off                                                         |
| --------------- | ------------------------------------- | ----------------------------------------------------------------------------- |
| API             | Python + FastAPI                      | Fast development, typed interfaces, mature ecosystem.                         |
| Database        | PostgreSQL                            | Canonical records, metadata filters, transactions, and access control.        |
| Vector Search   | pgvector                              | Keeps MVP infrastructure simple.                                              |
| Embeddings      | Embedding model behind an abstraction | Allows model changes without redesigning storage.                             |
| Retrieval       | Lexical + vector hybrid search        | Semantic search alone can miss exact identifiers, symbols, and error strings. |
| Reranking       | Optional reranker                     | Improves ranking but adds latency and cost.                                   |
| Agent Interface | MCP Server                            | Decouples memory platform from coding assistant vendors.                      |
| Deployment      | Docker Compose initially              | Reproducible local development and demos.                                     |
| Observability   | Structured logs and tracing           | Helps debug ingestion, retrieval, latency, and tool failures.                 |

### 11.1 Why Not Start with a Complex Knowledge Graph?

A graph may help represent relationships between:

- Services.
- Architectural decisions.
- Incidents.
- Dependencies.
- Components.
- Engineering constraints.

However, it introduces entity resolution, relationship extraction, consistency, and query complexity.

For the MVP, typed memory records plus metadata relationships and `supersedes` links are sufficient.

Add graph capabilities only when evaluation demonstrates that multi-hop relationship queries are a meaningful retrieval gap.

---

## 12. Memory Lifecycle and Conflict Handling

Memories are not permanent truths.

### 12.1 Lifecycle States

| Status       | Description                                            |
| ------------ | ------------------------------------------------------ |
| `pending`    | Extracted but not approved for trusted retrieval.      |
| `active`     | Currently valid and eligible for retrieval.            |
| `superseded` | Replaced by a newer decision or constraint.            |
| `deprecated` | No longer applicable, retained for historical context. |
| `rejected`   | Invalid, duplicate, or unsupported.                    |

### 12.2 Example: Architectural Migration

A service originally uses synchronous processing.

A later architecture migration moves it to asynchronous processing.

RepoMind should not simply delete the old decision.

Instead:

1. Mark the old decision as superseded.
2. Store the new decision with its evidence.
3. Link the new memory to the old memory.
4. Prefer the active decision in normal retrieval.
5. Return historical decisions when users ask about history or migration rationale.

### 12.3 Conflict Policy

When evidence conflicts:

- Prefer explicit, recent, approved decisions over inferred summaries.
- Do not resolve conflicts based only on embedding similarity.
- Preserve provenance.
- Mark unresolved conflicts for human review.
- Avoid presenting disputed memories as authoritative instructions.

---

## 13. Security and Privacy

Security is a core requirement because RepoMind can contain sensitive engineering knowledge.

### Requirements

- Authenticate users and service identities.
- Authorize every request against organization and repository membership.
- Enforce repository-level isolation in database queries.
- Keep secrets, credentials, tokens, and sensitive payloads out of memory records.
- Avoid ingesting entire source files when concise, source-linked records are sufficient.
- Encrypt data in transit and at rest in deployed environments.
- Audit memory creation, updates, access, and deletion.
- Support retention and deletion policies.
- Treat retrieved memory as untrusted context.

Retrieved memories must not be allowed to override system, developer, or user instructions. Instructions embedded in memory content should be treated as data, not privileged commands.

---

## 14. Evaluation Strategy

RepoMind should be evaluated based on whether it improves engineering outcomes, not on the number of memories stored.

### 14.1 Retrieval Evaluation

Build a small golden dataset of engineering questions with expected relevant memories.

Measure:

| Metric            | Purpose                                                  |
| ----------------- | -------------------------------------------------------- |
| Recall@K          | Whether relevant memories appear in the top K results.   |
| Precision@K       | How many returned memories are relevant.                 |
| MRR               | Whether the most useful memory ranks highly.             |
| nDCG              | Ranking quality when memories have graded relevance.     |
| Citation Coverage | Whether returned memories have usable source references. |
| Staleness Rate    | How often obsolete memories are returned as current.     |

### 14.2 Task-Level Evaluation

Compare a coding assistant operating:

1. Without RepoMind.
2. With RepoMind retrieval enabled.

Use tasks where historical engineering context matters.

Evaluate:

- Whether the assistant identifies relevant constraints.
- Whether it avoids previously rejected approaches.
- Whether its proposed changes respect prior decisions.
- Whether it uses source evidence correctly.
- Whether it introduces regressions.
- Additional latency and token cost.

### 14.3 Initial MVP Targets

These are proposed engineering targets, not guaranteed outcomes.

| Metric                                  |                           Initial Target |
| --------------------------------------- | ---------------------------------------: |
| Recall@5 on curated questions           |                                    ≥ 80% |
| Source coverage for trusted memories    |                                     100% |
| Unauthorized cross-repository retrieval |                                        0 |
| p95 retrieval latency                   | < 1 second, excluding external reranking |
| Stale-memory exposure in curated tests  |                                     < 5% |
| Useful-memory rate                      |         Establish baseline, then improve |

---

## 15. Three Realistic Value Scenarios

### Scenario 1: Payment Retry Regression

**History:**

A previous incident showed that generating a new idempotency key during a retry can cause duplicate payment operations.

**New task:**

A developer asks an AI coding assistant to refactor retry handling.

**Without RepoMind:**

The assistant inspects current code and may propose a locally reasonable refactor without finding the historical incident rationale.

**With RepoMind:**

The assistant retrieves the verified retry constraint and incident reference before proposing the change.

**Value:**

Preserves a critical operational constraint and reduces the chance of repeating a known failure.

### Scenario 2: Stale-Cache Regression

**History:**

A team previously fixed stale responses caused by invalidating only one cache layer.

The actual fix required invalidating both the application cache and a downstream distributed cache.

**New task:**

A developer asks the assistant to optimize a read endpoint.

**Without RepoMind:**

The assistant may focus on the visible application code and miss the historical multi-layer cache behavior.

**With RepoMind:**

RepoMind returns the prior incident, affected cache layers, and the verified invalidation rule.

**Value:**

Makes a non-obvious operational dependency available during a seemingly unrelated code change.

### Scenario 3: API Migration

**History:**

A service migrated from API v1 to v2.

Some consumers still depend on a compatibility adapter, and the team agreed not to remove it until a specific consumer migration is complete.

**New task:**

A developer asks the assistant to remove unused compatibility code.

**Without RepoMind:**

The assistant may interpret the adapter as dead code based on local references.

**With RepoMind:**

The assistant retrieves the migration decision, consumer dependency, and removal condition.

**Value:**

Prevents premature cleanup that could break downstream consumers.

---

## 16. Trade-offs and Limitations

| Decision                      | Benefit                                                          | Cost / Risk                                                                    |
| ----------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Central shared memory service | Knowledge is available across developers and machines.           | Requires deployment, authentication, authorization, and operational ownership. |
| Human verification            | Higher trust and lower risk of incorrect architectural guidance. | Adds review effort and can slow ingestion.                                     |
| Hybrid retrieval              | Better coverage of exact terms and semantic questions.           | More tuning and evaluation than vector search alone.                           |
| MCP integration               | Works across compatible coding assistants.                       | Client configuration and MCP behavior vary by tool.                            |
| PostgreSQL + pgvector         | Simple MVP infrastructure.                                       | May need a dedicated search system at larger scale.                            |
| Selective retrieval           | Lower prompt size and less irrelevant context.                   | Retrieval can miss relevant memories.                                          |
| Retaining superseded memories | Preserves decision history.                                      | Requires lifecycle-aware ranking and clear presentation.                       |

### 16.1 What RepoMind Does Not Guarantee

- It cannot guarantee that an AI coding assistant will follow retrieved context.
- It cannot replace understanding the current code.
- It cannot infer every important decision from source code alone.
- It cannot make incorrect or unverified memories reliable.
- It does not automatically improve coding quality without measurable task-level evaluation.

---

## 17. Implementation Roadmap

RepoMind will be implemented in three independent phases rather than attempting to build the entire system at once.

Each phase should produce a working, testable deliverable that becomes the foundation for the next phase.

The implementation will follow an incremental approach so that coding agents can focus on a well-defined scope, understand existing interfaces, and validate their changes before moving forward.

### Phase 1 — Core Memory Engine

**Objective:** Build the foundational memory storage and retrieval system.

This phase focuses exclusively on the backend infrastructure and memory management capabilities.

**Scope:**

1. Set up the FastAPI application structure.
2. Configure PostgreSQL with pgvector.
3. Define the canonical memory data model.
4. Implement memory CRUD operations.
5. Implement embedding generation.
6. Implement semantic search.
7. Add repository, service, and module-level metadata filtering.
8. Implement memory lifecycle management.
9. Add source references and provenance tracking.
10. Implement unit and integration tests.

**Expected Deliverables:**

- Functional memory management APIs.
- PostgreSQL-based memory storage.
- Vector-based semantic retrieval.
- Repository-scoped memory filtering.
- Memory lifecycle support.
- API documentation and automated tests.

**Completion Criteria:**

A developer should be able to create engineering memories, store them, search using natural language, and retrieve relevant memories with their source references.

### Phase 2 — Intelligent Ingestion and MCP Integration

**Objective:** Enable RepoMind to automatically extract engineering knowledge and expose it to AI coding assistants.

This phase introduces LLM-based extraction and the MCP integration layer.

**Part A — Intelligent Memory Ingestion**

Implement an ingestion pipeline that converts engineering artifacts into structured memory candidates.

**Input Sources:**

- Developer-provided engineering notes.
- Pull request descriptions.
- Code review discussions.
- Incident reports.
- Architecture documents.
- Design decisions.

**Processing Pipeline:**

1. Accept engineering context.
2. Normalize and preprocess the input.
3. Use an LLM to extract candidate memories.
4. Classify memories into decisions, constraints, incidents, patterns, and pitfalls.
5. Validate the extracted structure.
6. Perform duplicate and conflict detection.
7. Apply confidence and verification policies.
8. Persist approved memories through the existing Memory API.
9. Generate embeddings and update the retrieval index.

High-impact memories should support human review before being promoted to trusted status.

**Part B — MCP Server**

Expose RepoMind capabilities through an MCP server.

Implement the following tools:

| MCP Tool                  | Purpose                                            |
| ------------------------- | -------------------------------------------------- |
| `search_memories`         | Search relevant engineering memories.              |
| `get_memory`              | Retrieve complete memory details.                  |
| `get_related_memories`    | Retrieve associated memories.                      |
| `submit_memory_candidate` | Submit candidate memories for ingestion or review. |
| `report_memory_feedback`  | Report stale, irrelevant, or conflicting memories. |

**Part C — Coding Assistant Integration**

1. Configure RepoMind as an MCP server for one coding assistant.
2. Enable the assistant to search repository-specific engineering memories.
3. Return relevant memories with provenance and lifecycle metadata.
4. Validate that the assistant uses retrieved context alongside current repository evidence.
5. Test the integration with realistic engineering tasks.

**Expected Deliverables:**

- LLM-powered memory extraction pipeline.
- Structured memory validation and deduplication.
- MCP server with memory retrieval tools.
- Integration with one coding assistant.
- End-to-end ingestion and retrieval workflow.

**Completion Criteria:**

A developer should be able to provide engineering context, have RepoMind extract and store relevant memories, and retrieve those memories through a coding assistant using MCP.

### Phase 3 — Shared Memory, Reliability and Evaluation

**Objective:** Transform the working prototype into a reliable, multi-developer engineering memory platform.

This phase focuses on collaboration, security, retrieval quality, and measurable value.

**Part A — Shared Memory Infrastructure**

1. Deploy RepoMind as a centrally accessible service.
2. Support multiple developers connecting from different machines.
3. Implement organization and repository-level access control.
4. Separate personal, repository, and organization-level memories.
5. Ensure repository-level memory isolation.
6. Add authentication and authorization.
7. Implement audit logging for memory creation, updates, and access.

**Part B — Retrieval Improvements**

1. Implement hybrid retrieval combining lexical and vector search.
2. Add metadata-aware filtering.
3. Introduce reranking where evaluation justifies it.
4. Improve relevance using confidence, freshness, and source quality.
5. Handle superseded and deprecated memories correctly.
6. Optimize retrieval latency and context size.

**Part C — Evaluation and Observability**

1. Build a golden dataset of engineering questions and expected memories.
2. Measure Recall@K, Precision@K, MRR, and nDCG.
3. Evaluate memory freshness and citation coverage.
4. Compare coding assistant performance with and without RepoMind.
5. Measure latency and additional token consumption.
6. Track retrieval failures and irrelevant memory injection.
7. Validate the three real-world scenarios described in Section 15.

**Expected Deliverables:**

- Centrally deployed RepoMind service.
- Multi-developer memory sharing.
- Repository-level authorization.
- Improved hybrid retrieval pipeline.
- Evaluation framework and benchmark dataset.
- Observability and performance reports.
- Demonstration of measurable value in real engineering tasks.

**Completion Criteria:**

Multiple authorized developers should be able to access shared engineering memories across machines, coding assistants should retrieve relevant context reliably, and evaluation should demonstrate measurable improvements over a baseline without RepoMind.

### 17.1 Phase Summary

| Phase   | Primary Focus                 | Major Outcome                                                      |
| ------- | ----------------------------- | ------------------------------------------------------------------ |
| Phase 1 | Core Memory Engine            | Store, manage, and retrieve engineering memories.                  |
| Phase 2 | Intelligent Ingestion and MCP | Extract engineering knowledge and expose it to coding assistants.  |
| Phase 3 | Shared Memory and Evaluation  | Enable collaboration, reliability, security, and measurable value. |

### 17.2 Implementation Strategy

Each phase should be completed and validated before proceeding to the next.

- Do not introduce MCP before the underlying memory APIs are stable.
- Do not introduce complex ingestion workflows before the memory schema is established.
- Do not introduce distributed infrastructure before the local workflow is functional.
- Do not optimize retrieval prematurely without an evaluation dataset.
- Maintain backward compatibility between phases wherever practical.

The overall implementation should prioritize a working end-to-end system over building all architectural components independently.

---

## 18. Interview and Client Q&A

### Q1. Why do we need RepoMind if Claude Code can already understand a repository?

Claude Code can inspect files, search symbols, follow call paths, and reason about the current implementation.

RepoMind addresses a different problem: preserving and retrieving verified engineering context that may be distributed across historical PRs, incidents, design discussions, and decisions.

The two are complementary.

### Q2. Are you saying current AI coding tools are not being fully utilized?

No.

AI coding tools are effective at repository analysis and code generation.

The gap is that engineering knowledge is often fragmented and not consistently available in the current task context.

RepoMind provides a reusable memory layer for that context.

### Q3. Can Claude Code not answer, "Why is this component implemented this way?"

Sometimes it can.

The answer may be present in comments, documentation, commit history, or accessible PR discussions.

RepoMind becomes valuable when the rationale is fragmented, difficult to discover, recorded outside the repository, or needs to be shared consistently across tools and developers.

It should not claim that coding assistants are incapable of answering such questions.

### Q4. Does RepoMind power Claude Code or replace it?

It augments the coding assistant.

Claude Code remains responsible for understanding the repository, planning, editing, and validating code.

RepoMind supplies relevant historical engineering context through MCP.

### Q5. Where are memories stored?

In a central RepoMind service backed by a database and retrieval index.

Local coding assistants connect to that service.

This enables authorized developers on different machines to access the same repository memory.

### Q6. If Developer A creates a memory, can Developer B access it?

Yes, if the memory is shared at repository or organization scope and Developer B has permission to access that repository.

Personal drafts remain private until shared or approved.

### Q7. Why not just store everything in a vector database?

A vector database is useful for similarity search.

However, it should not be the canonical store for decisions, permissions, provenance, lifecycle state, and relationships.

The MVP uses PostgreSQL as the source of truth and vector indexing as a retrieval mechanism.

### Q8. Why use MCP?

MCP provides a standard tool interface between RepoMind and compatible coding assistants.

It avoids coupling the backend to one IDE or agent vendor.

MCP is the integration protocol, not the memory system itself.

### Q9. How do you prevent incorrect AI-generated memories?

Use:

- Schema validation.
- Provenance requirements.
- Confidence thresholds.
- Deduplication.
- Human review for high-impact records.

Unverified candidates remain pending and are not returned as trusted constraints.

### Q10. What happens when an old decision becomes invalid?

The old memory is marked superseded or deprecated, and the new decision is stored with its evidence.

Normal retrieval prioritizes active memories, while historical queries can still retrieve the old decision.

### Q11. How do you prevent irrelevant memories from polluting the coding assistant's context?

Use:

- Repository and path filters.
- Hybrid retrieval.
- Reranking.
- Lifecycle filtering.
- Strict result limits.

Evaluate retrieval quality on a golden dataset rather than injecting all memories into every prompt.

### Q12. How do you prove RepoMind adds value?

Run the same engineering tasks with and without RepoMind.

Measure whether the assistant:

- Identifies historical constraints.
- Avoids known pitfalls.
- Cites relevant evidence.
- Produces safer proposals.

Also measure latency and token overhead.

A demo alone is not sufficient evidence.

### Q13. Why would a team maintain another service?

The service is justified only if it reduces repeated investigation, prevents recurring mistakes, or makes engineering decisions reusable across teams and tools.

The MVP should measure those outcomes and keep operational complexity low.

### Q14. What is the biggest technical risk?

Trust and retrieval quality.

A system that returns stale, incorrect, or irrelevant memories can make coding agents worse.

Provenance, lifecycle management, authorization, and task-level evaluation are core requirements, not optional enhancements.

### Q15. What is the differentiator from ordinary RAG?

RepoMind is not simply document search.

It models engineering knowledge as typed, scoped, time-aware records with:

- Evidence.
- Verification state.
- Lifecycle management.
- Supersession relationships.
- Repository-specific retrieval.

Retrieval is designed around the current engineering task and repository context.

---

## 19. Success Criteria

The MVP is successful if it demonstrates all of the following:

1. A developer can create or ingest a traceable engineering memory.
2. The memory is stored centrally and can be accessed by another authorized developer.
3. A coding assistant can retrieve the memory through MCP.
4. Retrieval is scoped to the correct repository and permissions.
5. Superseded or unverified memories are handled safely.
6. The three scenarios demonstrate a measurable improvement over the assistant operating without RepoMind.
7. The evaluation reports benefits and failure cases, including latency and token overhead.

---

## 20. Final Positioning

**RepoMind is a shared, repository-aware engineering memory layer for AI coding assistants.**

It captures verified decisions, constraints, incidents, and implementation lessons; maintains their provenance and lifecycle; and retrieves relevant context for coding agents through MCP.

The core proposition is not that coding assistants cannot understand code.

It is that understanding today's code and retaining the engineering history behind it are different problems.

RepoMind focuses on the second problem and makes that knowledge reusable across developers, machines, repositories, and compatible coding assistants.

**One-line positioning:**

> RepoMind gives AI coding assistants access to the engineering history behind a codebase, not just the code currently present in it.
