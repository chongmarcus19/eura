# Create Agent.md Prompt

Generate a comprehensive agent.md file for the specified component/module of the Mira fashion AI assistant project.

## Context
Mira is an AI-powered fashion assistant that helps users with outfit recommendations, virtual try-ons, and wardrobe management.

### Tech Stack

**Backend (Python):**
- FastAPI + Uvicorn (REST API)
- PostgreSQL + psycopg2-binary (database)
- PyTorch + TorchVision (ML framework)
- Marqo-FashionCLIP via open_clip_torch (fashion embeddings)
- OpenAI API + Google Gemini (LLMs)
- LiveKit + Deepgram + Silero (voice/video agents)
- MediaPipe (face detection for skin tone)
- OpenCV, PIL, scikit-image (image processing)
- scikit-learn (clustering, analysis)
- python-jose + PyJWT + passlib (authentication)

**Frontend/Mobile:**
- React Native 0.81.5 + Expo ~54.0
- TypeScript ~5.9.2
- NativeWind + Tailwind CSS (styling)
- React Navigation (navigation)
- @livekit/react-native (voice/video)
- Axios (HTTP client)
- expo-camera, expo-image-picker, expo-av (media)

**Additional Services:**
- Mira Mart: Flask 3.0 microservice
- Pinterest Integration: httpx async client with OAuth2 PKCE
- Deployment: EAS CLI (Expo Application Services)

**Database:**
- PostgreSQL with custom triggers for style DNA management

## Input Required
- **Component Path**: [Specify the directory/module path, e.g., `backend/methods/`, `frontend/src/components/`]
- **Component Name**: [Specify the component name, e.g., "Outfit Generation System", "Chat Interface"]
- **Component Complexity**: [Select: "Simple", "Standard", or "Complex" - see Template Selection Guide below]

## Template Selection Guide

Choose the appropriate template based on component complexity:

### 🟢 Simple Template (5-7 sections)
Use for: Utility modules, helpers, single-purpose services
- Sections: 0, 1, 3, 6, 15 (Required only)
- Example: Color utilities, image compression helpers

### 🟡 Standard Template (10-12 sections)
Use for: Most components, API routes, UI components
- Sections: All Required + common Optional sections
- Example: API endpoints, UI screens, service integrations

### 🔴 Complex Template (All 15+ sections)
Use for: Core systems, multi-component modules, critical infrastructure
- Sections: All sections (Required + Optional)
- Example: Controller, Methods, LiveKit agent, Database layer

**Note**: This guide uses the Complex template by default. Omit optional sections for simpler components.

## Agent.md Structure

Create an agent.md file with the following sections:

### 0. How to Run/Test This Component **[REQUIRED]**
- **Quick Start Command**: Single command to run/test this component
- **Local Development**: How to run in isolation during development
- **Validation**: How to verify it's working correctly
- **Common Test Commands**: Most-used commands for this component
- **Dependencies Setup**: What needs to be running first (DB, services, etc.)

```bash
# Example: Run the component
cd backend && python -m methods.generation

# Example: Test the component
pytest backend/tests/test_methods.py -v

# Example: Start with dependencies
docker-compose up postgres && uvicorn api.main:app --reload
```

### 1. Overview **[REQUIRED]**
- **Purpose**: What this component does and why it exists in the Mira ecosystem
- **Scope**: What's included and what's not
- **Key Responsibilities**: Primary functions and capabilities
- **Quick Start**: 2-3 sentences on what an agent needs to know immediately

### 2. Architecture
- **Design Pattern**: Architecture pattern used (MVC, component-based, service layer, etc.)
- **Key Components**: Major files/classes and their roles
- **Data Flow**: How data moves through this component (with diagrams if helpful)
- **Dependencies**: 
  - Internal dependencies (other Mira modules)
  - External dependencies (third-party packages with versions)
- **State Management**: How state is handled (if applicable)

### 2.5. Related Components & Dependencies Map **[REQUIRED]**

**Architecture Context:**
```mermaid
graph TD
    A[Component Name] --> B[Dependency 1]
    A --> C[Dependency 2]
    D[Consumer 1] --> A
    E[Consumer 2] --> A
```

**Relationship Map:**
- **Parent/Container**: What higher-level system contains this?
- **Siblings**: Related components at the same level
- **Children/Sub-components**: What does this component contain?
- **Upstream**: What does this consume? (data sources, services)
- **Downstream**: What consumes this? (who depends on this component)

**Import/Export Summary:**
```python
# What this component imports from other Mira modules
from backend.services.storage import ClosetDatabase
from backend.controller import MiraController

# What other components import from this
# Used by: backend/api/routes/outfit.py, livekit/agent.py
```

### 3. File Structure **[REQUIRED]**
```
component/
├── file1.py - Brief description of purpose [CORE - modify with caution]
├── file2.py - Brief description of purpose [SAFE to modify]
└── subfolder/
    └── file3.py - Brief description of purpose
```

**File Risk Levels:**
- 🔴 **CRITICAL**: Changes here can break multiple systems
- 🟡 **MODERATE**: Affects this component and direct dependents
- 🟢 **SAFE**: Isolated changes, minimal risk

### 4. Key Concepts & Patterns **[REQUIRED]**
- **Coding Conventions**: Specific to this component
- **Design Patterns**: Patterns in use (e.g., Factory, Observer, Strategy)
- **Important Abstractions**: Key interfaces or base classes
- **Data Models**: Core data structures and schemas
- **Common Pitfalls**: Known issues to avoid

### 5. Development Guide **[REQUIRED]**

#### 5.0 ⚠️ Before You Modify

**Pre-Change Checklist:**
- [ ] Understand what components depend on this (see Section 2.5)
- [ ] Check if changes require database migrations
- [ ] Verify authentication/authorization requirements
- [ ] Review existing tests that might break
- [ ] Check if this affects API contracts (breaking changes?)
- [ ] Ensure you have the component running locally (Section 0)

**Common Mistakes to Avoid:**
1. [List component-specific pitfalls]
2. [e.g., "Don't modify item_id format - breaks frontend assumptions"]
3. [e.g., "Always validate user_id before DB queries"]

**Safe Modification Zones:**
- ✅ Internal helper functions
- ✅ Logging and error messages
- ✅ Comments and documentation
- ⚠️ Public API signatures (requires version bump)
- ⚠️ Database schema (requires migration)
- ❌ Core business logic without tests

#### 5.1 Setup Requirements
- Environment variables needed
- Configuration files
- Dependencies and installation
- Local development setup

#### 5.2 Common Tasks
- **Adding a New Feature**: Step-by-step guide
- **Modifying Existing Functionality**: Best practices
- **Extending the Component**: Extension points and patterns
- **Adding New Endpoints/Routes** (if applicable)

#### 5.3 Testing Strategy
- Test file locations
- How to run tests
- Testing patterns used
- Coverage expectations

#### 5.4 Debugging Tips
- Common issues and solutions
- Logging patterns
- Debug tools and techniques

### 6. API Reference **[REQUIRED if component exposes APIs/functions]**

#### Public Functions/Methods
```python
def function_name(param1: Type, param2: Type) -> ReturnType:
    """
    Brief description
    
    Args:
        param1: Description
        param2: Description
    
    Returns:
        Description of return value
    """
```

#### Important Classes/Interfaces
- Class purpose and usage
- Key methods
- Example usage

#### Configuration Options
- Environment variables
- Config file options
- Default values

### 7. Integration Points **[REQUIRED]**
- **Upstream Dependencies**: What this component consumes
- **Downstream Consumers**: What depends on this component
- **Events/Hooks**: Available extension points
- **Expected Inputs**: Format and validation rules
- **Outputs/Returns**: Format and guarantees
- **Breaking Change Impact**: What breaks if you change interfaces here?

### 8. Data Flow & State **[OPTIONAL - Required for stateful components]**
- How data enters the component
- Transformations applied
- Where data is persisted
- Caching strategies
- State lifecycle

### 9. Performance Considerations **[OPTIONAL - Required for performance-critical components]**
- **Bottlenecks**: Known performance issues
- **Optimization Strategies**: Applied or recommended
- **Resource Requirements**: Memory, CPU, network
- **Scalability**: Current limits and scaling approach

### 10. Security & Privacy **[OPTIONAL - Required if handling user data/auth]**
- **Sensitive Data**: What data is handled and how
- **Authentication**: Requirements and implementation
- **Authorization**: Permission model
- **Data Sanitization**: Input validation and cleaning
- **Privacy Compliance**: PII handling, data retention

### 11. Error Handling **[REQUIRED]**
- Error handling patterns
- Common errors and their meanings
- Logging and monitoring
- Recovery strategies

### 12. Configuration & Environment **[REQUIRED if uses env vars/config]**
```bash
# Required environment variables
VARIABLE_NAME=description_and_example_value
```
- Configuration file locations
- Feature flags
- Environment-specific settings

### 13. Database & Storage **[OPTIONAL - Required if interacts with DB]**
- Tables/collections used
- Schema information
- Migrations
- Queries and indexes

### 14. Future Roadmap **[OPTIONAL]**
- **Planned Improvements**: What's coming next
- **Known Limitations**: Current constraints
- **Tech Debt**: Items to address
- **Deprecation Plans**: What's being phased out

### 15. Quick Reference **[REQUIRED]**

#### Most Frequently Modified Files
1. `path/to/file1.py` - Common reason for modification (🟢 Safe)
2. `path/to/file2.py` - Common reason for modification (🟡 Moderate)

#### Typical User Journeys (if user-facing)
1. **User wants to [action]** → flows through this component → results in [outcome]
2. **Common scenario**: [describe]

#### Common Commands
```bash
# Command description
command here

# Another command description
another command
```

#### Useful Code Snippets
```python
# Common pattern example
code here
```

#### Troubleshooting Checklist
- [ ] Check 1
- [ ] Check 2
- [ ] Check 3

## Mini-Example: What Good Agent.md Looks Like

```markdown
# Backend Methods - Outfit Generation

## 0. How to Run/Test This Component
```bash
# Run generation in isolation
python -m backend.methods.generation

# Test the component
pytest backend/tests/test_generation.py -v
```

## 1. Overview
**Purpose**: Generates outfit recommendations by combining closet items using LLM reasoning and FashionCLIP embeddings.

**Critical Level**: 🔴 HIGH - Core product functionality

**Quick Start**: This module takes user preferences + closet items → generates outfit combinations → returns scored recommendations. Uses OpenAI for reasoning and FashionCLIP for visual compatibility.

## 2.5. Related Components & Dependencies Map
**Upstream**: 
- `backend/services/storage/closet_db.py` (fetch items)
- `backend/services/llm/openai_client.py` (GPT reasoning)
- `backend/services/computer_vision/fashion_clip.py` (embeddings)

**Downstream**:
- `backend/api/routes/outfit.py` (REST API)
- `livekit/agent.py` (voice agent)

## 3. File Structure
```
methods/
├── generation.py - 🔴 CRITICAL: Core outfit generation logic
├── retrieval.py - 🟢 SAFE: Item search and filtering
└── rating.py - 🟡 MODERATE: Outfit scoring algorithms
```

## 5.0 ⚠️ Before You Modify
**Common Mistakes:**
1. ❌ Don't change outfit schema without updating API routes
2. ❌ Don't remove item attributes - frontend depends on them
3. ✅ DO add new optional fields (backwards compatible)
```

---

## Output Format Guidelines
- Write in clear, concise Markdown
- Use code blocks with language specifiers
- Include file path references as clickable links where possible
- Keep technical but accessible
- Focus on what an AI agent needs to effectively work on this component
- Include real examples from the codebase, not hypothetical ones
- Document the actual implementation, not the ideal state
- Highlight any Mira-specific conventions or non-standard approaches
- Use tables for structured data when helpful
- Add mermaid diagrams for complex flows

## Analysis Instructions

When creating an agent.md file:

1. **Read Thoroughly**: Examine all files in the specified component directory
2. **Analyze Patterns**: Identify code structure, patterns, and architectural decisions
3. **Review Documentation**: Check existing docs, comments, and docstrings
4. **Map Dependencies**: Trace both internal and external dependencies
5. **Identify Interfaces**: Document key abstractions and contracts
6. **Find Examples**: Include actual usage examples from the codebase
7. **Be Honest**: Document actual state, including tech debt and limitations
8. **Think Like an Agent**: What would you need to know to make changes here?
9. **Cross-Reference**: Link to related components and documentation
10. **Validate**: Ensure all file paths and code examples are accurate

## AI Agent Optimization

The agent.md should answer these questions:
- How do I make a simple change here?
- What will break if I modify this?
- Where are the extension points?
- What are the testing requirements?
- Who/what depends on this?
- What's the typical workflow for this component?
- Where do I find examples of similar implementations?

## Success Criteria

A good agent.md file allows an AI agent to:
✅ Understand the component's purpose in 30 seconds
✅ Make a simple change without breaking things
✅ Know where to add new features
✅ Understand the testing requirements
✅ Identify integration points
✅ Debug common issues
✅ Follow project conventions
