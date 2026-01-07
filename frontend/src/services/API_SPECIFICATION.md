# Mira Backend API Specification

This document provides a comprehensive specification for all API endpoints required by the Mira frontend application. Backend developers should implement these endpoints to enable full functionality.

## Table of Contents
1. [Overview](#overview)
2. [Authentication](#authentication)
3. [User Management](#user-management)
4. [Closet Management](#closet-management)
5. [Outfit Management](#outfit-management)
6. [Conversation/AI](#conversationai)
7. [Common Response Formats](#common-response-formats)
8. [Error Handling](#error-handling)

---

## Overview

### Base Configuration
- **Base URL**: Configure via `VITE_API_BASE_URL` environment variable
- **Content-Type**: `application/json` (unless uploading files)
- **Authentication**: Bearer token in `Authorization` header

### Standard Response Wrapper
All API responses should follow this structure:

```typescript
interface ApiResponse<T> {
  success: boolean;
  data: T;
  message?: string;
  error?: string;
}

interface PaginatedResponse<T> {
  success: boolean;
  data: T[];
  pagination: {
    page: number;
    limit: number;
    total: number;
    totalPages: number;
    hasMore: boolean;
  };
}
```

---

## Authentication

### POST /auth/register
Register a new user account.

**Request Body:**
```typescript
{
  email: string;           // User email address
  password: string;        // Password (min 8 chars recommended)
  name: string;            // Display name
  styleProfile?: {         // Optional initial style profile
    favoriteColors: string[];
    preferredStyles: string[];
    avoidColors: string[];
    bodyType?: string;
    lifestyle?: string;
  };
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    user: {
      id: string;
      email: string;
      name: string;
      avatar?: string;
      styleProfile?: StyleProfile;
      preferences: UserPreferences;
      createdAt: string;      // ISO date
      updatedAt: string;      // ISO date
    },
    accessToken: string,      // JWT access token
    refreshToken: string      // JWT refresh token
  }
}
```

### POST /auth/login
Authenticate an existing user.

**Request Body:**
```typescript
{
  email: string;
  password: string;
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    user: User,
    accessToken: string,
    refreshToken: string
  }
}
```

### POST /auth/refresh
Refresh an expired access token.

**Request Body:**
```typescript
{
  refreshToken: string;
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    accessToken: string,
    refreshToken: string
  }
}
```

### POST /auth/logout
Invalidate the current session.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  message: "Logged out successfully"
}
```

### POST /auth/forgot-password
Initiate password reset flow.

**Request Body:**
```typescript
{
  email: string;
}
```

**Response:**
```typescript
{
  success: true,
  message: "Password reset email sent"
}
```

### POST /auth/reset-password
Complete password reset with token.

**Request Body:**
```typescript
{
  token: string;           // Token from reset email
  newPassword: string;
}
```

**Response:**
```typescript
{
  success: true,
  message: "Password reset successfully"
}
```

---

## User Management

### GET /user/profile
Get the current user's profile.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: {
    id: string;
    email: string;
    name: string;
    avatar?: string;
    styleProfile?: {
      favoriteColors: string[];
      preferredStyles: string[];
      avoidColors: string[];
      bodyType?: string;
      lifestyle?: string;
    };
    preferences: {
      notifications: boolean;
      darkMode: boolean;
      language: string;
      measurementUnit: 'metric' | 'imperial';
    };
    stats: {
      totalItems: number;
      totalOutfits: number;
      favoriteItems: number;
    };
    createdAt: string;
    updatedAt: string;
  }
}
```

### PUT /user/profile
Update the current user's profile.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  name?: string;
  avatar?: string;         // Base64 or URL
  styleProfile?: StyleProfile;
  preferences?: UserPreferences;
}
```

**Response:**
```typescript
{
  success: true,
  data: User    // Updated user object
}
```

### PUT /user/style-profile
Update or create the user's style profile.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  favoriteColors: string[];     // e.g., ["Navy", "Black", "White"]
  preferredStyles: string[];    // e.g., ["Casual", "Smart Casual", "Minimalist"]
  avoidColors: string[];        // e.g., ["Orange", "Yellow"]
  bodyType?: string;            // e.g., "Athletic", "Slim", "Curvy"
  lifestyle?: string;           // e.g., "Professional", "Active", "Creative"
}
```

**Response:**
```typescript
{
  success: true,
  data: StyleProfile
}
```

### DELETE /user/account
Delete the current user's account.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  message: "Account deleted successfully"
}
```

---

## Closet Management

### GET /closet/items
Get paginated list of closet items with optional filtering.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| page | number | Page number (default: 1) |
| limit | number | Items per page (default: 20, max: 100) |
| category | string | Filter by category (e.g., "Tops", "Bottoms") |
| subcategory | string | Filter by subcategory (e.g., "T-Shirts") |
| color | string | Filter by color |
| brand | string | Filter by brand |
| occasion | string | Filter by occasion |
| season | string | Filter by season |
| isFavorite | boolean | Filter favorites only |
| search | string | Search in name, brand, notes |
| sortBy | string | Sort field (default: "createdAt") |
| sortOrder | string | "asc" or "desc" (default: "desc") |

**Response:**
```typescript
{
  success: true,
  data: [
    {
      id: string;
      userId: string;
      name: string;
      category: string;           // "Tops", "Bottoms", "Dresses", "Outerwear", "Shoes", "Accessories"
      subcategory: string;        // e.g., "T-Shirts", "Jeans", "Sneakers"
      color: string;
      secondaryColor?: string;
      pattern?: string;           // "Solid", "Striped", "Plaid", "Floral", etc.
      brand?: string;
      size?: string;
      material?: string;
      occasions: string[];        // ["Casual", "Work", "Formal", "Date Night", etc.]
      seasons: string[];          // ["Spring", "Summer", "Fall", "Winter"]
      imageUrl: string;
      thumbnailUrl?: string;
      purchaseDate?: string;
      purchasePrice?: number;
      notes?: string;
      wearCount: number;
      lastWornDate?: string;
      isFavorite: boolean;
      tags: string[];
      createdAt: string;
      updatedAt: string;
    }
  ],
  pagination: {
    page: 1,
    limit: 20,
    total: 150,
    totalPages: 8,
    hasMore: true
  }
}
```

### GET /closet/items/:id
Get a single closet item by ID.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: ClothingItem    // Full item object as above
}
```

### POST /closet/items
Create a new closet item.

**Headers:**
- `Authorization: Bearer <accessToken>`
- `Content-Type: multipart/form-data` (if uploading image)

**Request Body (FormData or JSON):**
```typescript
{
  name: string;
  category: string;
  subcategory: string;
  color: string;
  secondaryColor?: string;
  pattern?: string;
  brand?: string;
  size?: string;
  material?: string;
  occasions?: string[];
  seasons?: string[];
  image: File | string;     // File upload or base64 string
  purchaseDate?: string;
  purchasePrice?: number;
  notes?: string;
  tags?: string[];
}
```

**Response:**
```typescript
{
  success: true,
  data: ClothingItem,    // Created item with generated ID and URLs
  message: "Item added to closet"
}
```

### PUT /closet/items/:id
Update an existing closet item.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  // Any fields from ClothingItem that need updating
  name?: string;
  category?: string;
  // ... etc
}
```

**Response:**
```typescript
{
  success: true,
  data: ClothingItem,    // Updated item
  message: "Item updated successfully"
}
```

### DELETE /closet/items/:id
Delete a closet item.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  message: "Item deleted successfully"
}
```

### POST /closet/items/:id/favorite
Toggle favorite status for an item.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: ClothingItem,    // Updated item with new isFavorite value
  message: "Item favorited" | "Item unfavorited"
}
```

### POST /closet/items/:id/wear
Record that an item was worn (increment wear count).

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body (optional):**
```typescript
{
  date?: string;    // ISO date, defaults to today
}
```

**Response:**
```typescript
{
  success: true,
  data: ClothingItem,    // Updated with new wearCount and lastWornDate
}
```

### GET /closet/categories
Get category summary with counts.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: [
    { category: "Tops", count: 25, subcategories: ["T-Shirts", "Blouses", "Sweaters"] },
    { category: "Bottoms", count: 15, subcategories: ["Jeans", "Trousers", "Shorts"] },
    // ...
  ]
}
```

### POST /closet/analyze-image
AI-powered image analysis to auto-detect item attributes.

**Headers:**
- `Authorization: Bearer <accessToken>`
- `Content-Type: multipart/form-data`

**Request Body:**
```typescript
{
  image: File;    // Image file to analyze
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    suggestedCategory: string;
    suggestedSubcategory: string;
    suggestedColor: string;
    suggestedSecondaryColor?: string;
    suggestedPattern: string;
    suggestedBrand?: string;        // If brand logo detected
    suggestedMaterial?: string;
    suggestedOccasions: string[];
    suggestedSeasons: string[];
    confidence: number;             // 0-1 confidence score
  }
}
```

---

## Outfit Management

### GET /outfits
Get paginated list of user's outfits.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| page | number | Page number (default: 1) |
| limit | number | Items per page (default: 20) |
| occasion | string | Filter by occasion |
| season | string | Filter by season |
| isFavorite | boolean | Filter favorites only |
| tags | string | Comma-separated tags |
| sortBy | string | Sort field |
| sortOrder | string | "asc" or "desc" |

**Response:**
```typescript
{
  success: true,
  data: [
    {
      id: string;
      userId: string;
      name: string;
      items: ClothingItem[];      // Full item objects
      itemIds: string[];          // Item IDs for reference
      occasion?: string;
      season?: string;
      weather?: string;           // "Sunny", "Rainy", "Cold", "Hot"
      notes?: string;
      rating?: number;            // 1-5 user rating
      wearCount: number;
      lastWornDate?: string;
      isFavorite: boolean;
      isGenerated: boolean;       // AI-generated or user-created
      tags: string[];
      previewImageUrl?: string;   // Composite preview image
      createdAt: string;
      updatedAt: string;
    }
  ],
  pagination: { /* ... */ }
}
```

### GET /outfits/:id
Get a single outfit by ID.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: Outfit    // Full outfit object with populated items
}
```

### POST /outfits
Create a new outfit manually.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  name: string;
  itemIds: string[];        // Array of clothing item IDs
  occasion?: string;
  season?: string;
  weather?: string;
  notes?: string;
  tags?: string[];
}
```

**Response:**
```typescript
{
  success: true,
  data: Outfit,
  message: "Outfit created successfully"
}
```

### PUT /outfits/:id
Update an existing outfit.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  name?: string;
  itemIds?: string[];
  occasion?: string;
  // ... any outfit fields
}
```

**Response:**
```typescript
{
  success: true,
  data: Outfit,
  message: "Outfit updated successfully"
}
```

### DELETE /outfits/:id
Delete an outfit.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  message: "Outfit deleted successfully"
}
```

### POST /outfits/:id/favorite
Toggle favorite status for an outfit.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: Outfit
}
```

### POST /outfits/:id/rate
Rate an outfit.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  rating: number;    // 1-5
}
```

**Response:**
```typescript
{
  success: true,
  data: Outfit
}
```

### POST /outfits/generate
**AI-Powered Outfit Generation** - Core feature for Mira AI.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  occasion: string;           // Required: "Work", "Casual", "Date Night", etc.
  weather?: string;           // Current weather conditions
  temperature?: number;       // Current temperature
  preferences?: {
    style?: string;           // "Casual", "Formal", "Sporty", etc.
    colorPalette?: string[];  // Preferred colors for this outfit
    excludeItemIds?: string[]; // Items to exclude
    includeItemIds?: string[]; // Items that must be included
    mood?: string;            // "Bold", "Minimalist", "Professional"
  };
  count?: number;             // Number of outfit suggestions (default: 3)
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    suggestions: [
      {
        outfit: {
          id: string;           // Temporary ID until saved
          name: string;         // AI-generated name
          items: ClothingItem[];
          itemIds: string[];
          occasion: string;
          isGenerated: true;
          reasoning: string;    // AI explanation for the outfit choice
          styleNotes: string;   // Styling tips
        },
        matchScore: number;     // 0-100 how well it matches the request
        alternatives: {         // Alternative items that could work
          [slotType: string]: ClothingItem[];
        };
      }
    ],
    styleAdvice: string;        // General styling advice for the occasion
  }
}
```

### POST /outfits/randomize
Get a random outfit suggestion.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  constraints?: {
    occasion?: string;
    season?: string;
    excludeRecentlyWorn?: boolean;    // Exclude items worn in last N days
    recentDays?: number;              // Default: 7
  };
}
```

**Response:**
```typescript
{
  success: true,
  data: Outfit    // Random outfit suggestion
}
```

### GET /outfits/scheduled
Get outfits scheduled for a date range.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| startDate | string | ISO date for range start |
| endDate | string | ISO date for range end |

**Response:**
```typescript
{
  success: true,
  data: [
    {
      date: string;             // ISO date
      outfit: Outfit;
      occasion?: string;
      notes?: string;
    }
  ]
}
```

### POST /outfits/schedule
Schedule an outfit for a specific date.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  outfitId: string;
  date: string;             // ISO date
  occasion?: string;        // Event name or occasion
  notes?: string;
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    id: string;
    outfitId: string;
    date: string;
    outfit: Outfit;
    occasion?: string;
    notes?: string;
  },
  message: "Outfit scheduled successfully"
}
```

### DELETE /outfits/schedule/:scheduleId
Remove a scheduled outfit.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  message: "Schedule removed"
}
```

---

## Conversation/AI

### POST /conversation/start
Start a new conversation with Mira AI.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  context?: {
    currentOutfit?: string[];     // Item IDs of what user is wearing/considering
    occasion?: string;
    location?: string;
    weather?: {
      condition: string;
      temperature: number;
    };
  };
  initialMessage?: string;        // Optional first message
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    conversation: {
      id: string;
      userId: string;
      startedAt: string;
      context: ConversationContext;
      messages: Message[];
    },
    greeting: string;             // Mira's personalized greeting
  }
}
```

### POST /conversation/:id/message
Send a text message in a conversation.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  content: string;              // User's message text
  attachments?: {
    type: 'image' | 'outfit' | 'item';
    data: string;               // Base64 image or ID
  }[];
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    userMessage: {
      id: string;
      role: 'user';
      content: string;
      timestamp: string;
      attachments?: MessageAttachment[];
    },
    assistantMessage: {
      id: string;
      role: 'assistant';
      content: string;
      timestamp: string;
      suggestions?: {
        type: 'outfit' | 'item' | 'action';
        data: any;              // Outfit object, item object, or action details
        label: string;
      }[];
      actions?: {
        type: string;           // "show_outfit", "add_to_calendar", etc.
        label: string;
        payload: any;
      }[];
    }
  }
}
```

### POST /conversation/:id/voice
Send voice input for transcription and response.

**Headers:**
- `Authorization: Bearer <accessToken>`
- `Content-Type: multipart/form-data`

**Request Body:**
```typescript
{
  audio: File;                  // Audio file (WAV, M4A, MP3)
  duration: number;             // Duration in seconds
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    transcription: string;      // Transcribed text from audio
    userMessage: Message;
    assistantMessage: Message;
    audioResponse?: {
      url: string;              // URL to audio response (optional TTS)
      duration: number;
    };
  }
}
```

### GET /conversation/:id
Get a conversation by ID with full message history.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  data: Conversation    // Full conversation with all messages
}
```

### GET /conversation/history
Get user's conversation history.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| page | number | Page number |
| limit | number | Conversations per page |

**Response:**
```typescript
{
  success: true,
  data: [
    {
      id: string;
      startedAt: string;
      endedAt?: string;
      messageCount: number;
      lastMessage: {
        content: string;
        timestamp: string;
      };
      context?: ConversationContext;
    }
  ],
  pagination: { /* ... */ }
}
```

### DELETE /conversation/:id
Delete a conversation.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Response:**
```typescript
{
  success: true,
  message: "Conversation deleted"
}
```

### POST /conversation/style-advice
Get quick style advice without a full conversation.

**Headers:**
- `Authorization: Bearer <accessToken>`

**Request Body:**
```typescript
{
  question: string;             // Style question
  context?: {
    itemIds?: string[];         // Relevant items
    occasion?: string;
    weather?: string;
  };
}
```

**Response:**
```typescript
{
  success: true,
  data: {
    advice: string;             // AI-generated advice
    suggestions?: {
      type: 'outfit' | 'item';
      data: Outfit | ClothingItem;
      reason: string;
    }[];
  }
}
```

---

## Common Response Formats

### Success Response
```typescript
{
  success: true,
  data: T,                      // Response data
  message?: string              // Optional success message
}
```

### Error Response
```typescript
{
  success: false,
  error: string,                // Error message
  code?: string,                // Error code for client handling
  details?: any                 // Additional error details
}
```

---

## Error Handling

### HTTP Status Codes
| Status | Description |
|--------|-------------|
| 200 | Success |
| 201 | Created |
| 400 | Bad Request - Invalid input |
| 401 | Unauthorized - Invalid/expired token |
| 403 | Forbidden - Insufficient permissions |
| 404 | Not Found |
| 409 | Conflict - Resource already exists |
| 422 | Unprocessable Entity - Validation error |
| 429 | Too Many Requests - Rate limited |
| 500 | Internal Server Error |

### Error Codes
| Code | Description |
|------|-------------|
| `AUTH_INVALID_CREDENTIALS` | Wrong email/password |
| `AUTH_TOKEN_EXPIRED` | Access token expired |
| `AUTH_TOKEN_INVALID` | Invalid token format |
| `AUTH_REFRESH_FAILED` | Refresh token invalid/expired |
| `USER_NOT_FOUND` | User doesn't exist |
| `USER_ALREADY_EXISTS` | Email already registered |
| `ITEM_NOT_FOUND` | Clothing item not found |
| `OUTFIT_NOT_FOUND` | Outfit not found |
| `VALIDATION_ERROR` | Request validation failed |
| `FILE_TOO_LARGE` | Uploaded file exceeds limit |
| `UNSUPPORTED_FILE_TYPE` | File type not supported |
| `RATE_LIMITED` | Too many requests |
| `AI_SERVICE_ERROR` | AI service unavailable |

---

## File Upload Requirements

### Image Uploads
- **Supported formats**: JPEG, PNG, WebP, HEIC
- **Max file size**: 10MB
- **Recommended dimensions**: 1000x1000 pixels minimum
- **Aspect ratio**: 1:1 (square) preferred, will be cropped if necessary

### Audio Uploads (Voice)
- **Supported formats**: WAV, M4A, MP3, AAC
- **Max file size**: 25MB
- **Max duration**: 60 seconds
- **Sample rate**: 16kHz minimum recommended

---

## Rate Limiting

| Endpoint Type | Limit |
|---------------|-------|
| Authentication | 10 requests/minute |
| Standard API | 100 requests/minute |
| AI Generation | 20 requests/minute |
| File Upload | 30 requests/minute |

Rate limit headers are included in responses:
- `X-RateLimit-Limit`: Maximum requests allowed
- `X-RateLimit-Remaining`: Requests remaining
- `X-RateLimit-Reset`: Unix timestamp when limit resets

---

## WebSocket (Optional Enhancement)

For real-time features, consider implementing WebSocket support:

### Connection
```
wss://api.mira.app/ws?token=<accessToken>
```

### Events
| Event | Description |
|-------|-------------|
| `outfit.generated` | AI outfit generation complete |
| `conversation.message` | New message in conversation |
| `item.analyzed` | Image analysis complete |
| `sync.update` | Data sync notification |

---

## Notes for Backend Implementation

1. **Authentication**: Use JWT with short-lived access tokens (15 min) and longer-lived refresh tokens (7 days).

2. **Image Processing**: Implement image optimization (resize, compress) on upload. Store in cloud storage (S3, GCS) and return CDN URLs.

3. **AI Integration**: The outfit generation and conversation features should integrate with an LLM (GPT-4, Claude) with access to user's closet data and style profile.

4. **Caching**: Implement caching for frequently accessed data (user profile, categories, recent items).

5. **Search**: Consider implementing full-text search for closet items using Elasticsearch or similar.

6. **Analytics**: Track user interactions for improving AI recommendations.

---

*This specification was generated for the Mira Fashion AI application frontend. Version 1.0*
