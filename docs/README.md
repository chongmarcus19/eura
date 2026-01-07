# Mira Documentation

Welcome to the **Mira AI Fashion Assistant** technical documentation.

## 📚 Documentation Index

### Main Documentation
- **[V1.md](V1.md)** - **START HERE** - Comprehensive V1 technical documentation for new engineers
  - System architecture and components
  - Complete user flows with sequence diagrams
  - Data model and database schema
  - All API endpoints with examples
  - AI pipeline (segmentation, embeddings, GPT-4V)
  - Outfit scoring algorithms
  - Local development setup
  - Deployment guides (backend, frontend, LiveKit)
  - Troubleshooting guide
  - Known limitations and future roadmap

### Component-Specific Documentation
- **[../backend/DATABASE_SCHEMA.md](../backend/DATABASE_SCHEMA.md)** - Database schema with pgvector setup
- **[../backend/BACKEND_README.md](../backend/BACKEND_README.md)** - Backend architecture details
- **[../frontend/README.md](../frontend/README.md)** - Frontend setup and development
- **[../livekit/README.md](../livekit/README.md)** - LiveKit agent configuration

## 🚀 Quick Start

New to the project? Follow this path:

1. **Read [V1.md](V1.md) Section 1-3** (30 min)
   - Understand system overview, architecture, and user flows

2. **Set up local environment** using [V1.md Section 9](V1.md#local-development-setup) (1-2 hours)
   - Install dependencies
   - Configure PostgreSQL + pgvector
   - Start backend and LiveKit agent
   - Run frontend on iOS simulator

3. **Explore the codebase** with [V1.md Section 2](V1.md#architecture)
   - Understand directory structure
   - Identify key files for each feature

4. **Test core workflows** from [V1.md Section 3](V1.md#user-flows)
   - Add item to closet (camera or upload)
   - Generate outfit recommendation
   - Rate outfit with AI feedback
   - Try LiveKit voice interaction

5. **Review API endpoints** in [V1.md Section 5](V1.md#api-endpoints)
   - Test with curl or Postman
   - Understand authentication flow
   - Explore rate limiting

6. **Dive into AI pipeline** in [V1.md Section 6](V1.md#ai-pipeline)
   - Understand segmentation process
   - Learn FashionCLIP embeddings
   - See GPT-4V semantic analysis

## 🛠️ Development Workflows

### Adding New Features

1. **API Endpoint:** Add route in `backend/api/routes/`
2. **Business Logic:** Implement in `backend/methods/`
3. **Database Changes:** Update schema in `backend/scripts/schema.sql`
4. **Frontend:** Add screen/component in `frontend/src/`
5. **Documentation:** Update relevant sections in V1.md

### Testing Changes

```bash
# Backend
cd /home/ubuntu/Mira/backend
source .venv/bin/activate
pytest tests/

# Frontend
cd /home/ubuntu/Mira/frontend
npm test

# End-to-end (manual for now)
# Follow user flows in V1.md Section 3
```

### Debugging

See [V1.md Section 11 - Troubleshooting](V1.md#troubleshooting) for common issues:
- Database connection errors
- LiveKit agent failures
- Frontend API connection issues
- Image quality problems

## 📊 Architecture Overview

```
Mobile App (Expo/React Native)
    ↓
FastAPI Backend (Python)
    ↓
PostgreSQL + pgvector
    ↓
AI Services (GPT-4V, FashionCLIP, SegFormer)

+ LiveKit Agent (Voice + Camera)
```

See [V1.md Section 2](V1.md#architecture) for detailed diagrams.

## 🔑 Key Concepts

### Image Processing Pipeline
1. **Capture:** Expo camera at 95% quality
2. **Segmentation:** SegFormer B2 removes background
3. **Embedding:** FashionCLIP generates 512-dim vector
4. **Analysis:** GPT-4V extracts semantic attributes
5. **Storage:** PostgreSQL with pgvector for similarity search

### Outfit Generation Algorithm
1. **Query closet:** Vector similarity search (cosine distance)
2. **Filter:** Formality, tone, occasion matching
3. **Score:** Hybrid scoring (structural rules + AI judgment)
4. **Rank:** Return top N outfits with reasoning

See [V1.md Section 7](V1.md#outfit-scoring-logic) for complete scoring logic.

## 🎯 What's in V1

✅ Camera-based item addition  
✅ AI outfit generation  
✅ Outfit rating with feedback  
✅ Voice interaction (LiveKit)  
✅ JWT authentication  
✅ PostgreSQL + pgvector  

## ❌ What's NOT in V1

See [V1.md Section 12](V1.md#limitations--future-work) for:
- Limitations (single item processing, iOS only, etc.)
- Future enhancements (Android, async jobs, AR try-on)
- Known bugs (image quality, connection pooling)

## 📞 Support

**Issues?** Check [V1.md Section 11 - Troubleshooting](V1.md#troubleshooting)

**Questions?** Review:
1. V1.md relevant sections
2. Component-specific READMEs
3. Code comments in key files

**Contributing?** Follow development workflow above and update V1.md with your changes.

---

**Last Updated:** January 2025  
**Documentation Version:** 1.0  
**System Version:** V1
