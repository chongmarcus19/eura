# Auth: Google + Apple + Email/Password
# Last updated: March 2026

## Overview

Add Google Sign-In and Apple Sign-In as fast-lane options alongside the existing
email/password form. No onboarding changes. All three auth paths converge on the
same post-auth navigation.

```
Before: Email/Password form → account created → onboarding
After:  Google or Apple or Email/Password → account created → onboarding (identical)
```

---

## Scope

### In scope
- Google Sign-In button
- Apple Sign-In button (required by App Store guideline 4.8 if any social login is added)
- Two new backend endpoints: `/auth/google` and `/auth/apple`
- Two new nullable columns on `users` table: `google_id`, `apple_id`
- Shared post-auth navigation handler used by all three paths

### Out of scope
- Any changes to the existing onboarding flow (color palette → Pinterest)
- Any changes to existing `/auth/register` or `/auth/login` endpoints
- Any changes to `mira_controller.py`

---

## 1. Dependencies

```bash
npx expo install @react-native-google-signin/google-signin
npx expo install expo-apple-authentication
```

Add to `app.json`:
```json
"ios": {
  "googleServicesFile": "./GoogleService-Info.plist",
  "usesAppleSignIn": true
}
```

Backend:
```bash
pip install google-auth
```

> `GoogleService-Info.plist` must be obtained from Google Cloud Console and placed
> in the project root. Add to `.gitignore` — do not commit it.

---

## 2. Database Migration

Add to `schema.sql`. Additive only — no existing columns touched.

```sql
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_id VARCHAR(255) UNIQUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS apple_id  VARCHAR(255) UNIQUE;
```

Both columns are nullable. Existing users are unaffected.

---

## 3. Backend — Two New Endpoints

File: `api/routes/auth.py`

**Do not modify existing `/auth/register` or `/auth/login`.**

### POST /auth/google

```python
@router.post("/auth/google")
async def google_auth(body: GoogleAuthRequest, db: Session = Depends(get_db)):
    """
    Verify Google id_token, upsert user, return JWT.
    """
    # 1. Verify token
    from google.oauth2 import id_token
    from google.auth.transport import requests as google_requests

    id_info = id_token.verify_oauth2_token(
        body.id_token,
        google_requests.Request(),
        GOOGLE_CLIENT_ID
    )

    google_sub = id_info["sub"]
    email      = id_info.get("email")
    name       = id_info.get("name")

    # 2. Upsert — match on google_id first, then fall back to email
    user = db.query(User).filter(User.google_id == google_sub).first()
    if not user and email:
        user = db.query(User).filter(User.email == email).first()

    is_new_user = user is None

    if is_new_user:
        user = User(email=email, name=name, google_id=google_sub)
        db.add(user)
    else:
        if not user.google_id:
            user.google_id = google_sub  # link existing email account
    db.commit()

    token = create_access_token({"sub": str(user.id)})
    return {"token": token, "is_new_user": is_new_user}
```

Pydantic schema:
```python
class GoogleAuthRequest(BaseModel):
    id_token: str
```

### POST /auth/apple

```python
@router.post("/auth/apple")
async def apple_auth(body: AppleAuthRequest, db: Session = Depends(get_db)):
    """
    Verify Apple identity_token, upsert user, return JWT.
    Apple only returns email on the very first sign-in — store it then.
    """
    import jwt
    from jwt.algorithms import RSAAlgorithm
    import requests

    # 1. Fetch Apple public keys and verify token
    apple_keys = requests.get("https://appleid.apple.com/auth/keys").json()
    header = jwt.get_unverified_header(body.identity_token)
    key = next(k for k in apple_keys["keys"] if k["kid"] == header["kid"])
    public_key = RSAAlgorithm.from_jwk(key)

    payload = jwt.decode(
        body.identity_token,
        public_key,
        algorithms=["RS256"],
        audience=APPLE_CLIENT_ID
    )

    apple_sub = payload["sub"]
    email     = payload.get("email")  # only present on first sign-in

    # 2. Upsert
    user = db.query(User).filter(User.apple_id == apple_sub).first()
    if not user and email:
        user = db.query(User).filter(User.email == email).first()

    is_new_user = user is None

    if is_new_user:
        user = User(
            email=email,
            name=body.full_name,
            apple_id=apple_sub
        )
        db.add(user)
    else:
        if not user.apple_id:
            user.apple_id = apple_sub
    db.commit()

    token = create_access_token({"sub": str(user.id)})
    return {"token": token, "is_new_user": is_new_user}
```

Pydantic schema:
```python
class AppleAuthRequest(BaseModel):
    identity_token: str
    full_name: Optional[str] = None
```

Add to `.env`:
```
GOOGLE_CLIENT_ID=your-ios-client-id.apps.googleusercontent.com
APPLE_CLIENT_ID=com.your.bundleid
```

---

## 4. Frontend

### 4a. Auth service — `services/api/auth.service.ts`

Add these two functions. Do not modify existing `signIn` / `signUp`.

```typescript
import { GoogleSignin } from '@react-native-google-signin/google-signin';
import * as AppleAuthentication from 'expo-apple-authentication';
import { api } from './client';

// Call once at app startup (e.g. in App.tsx)
export const configureGoogleSignIn = () => {
  GoogleSignin.configure({
    iosClientId: process.env.EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID,
  });
};

export const signInWithGoogle = async () => {
  await GoogleSignin.hasPlayServices();
  const { idToken } = await GoogleSignin.signIn();
  return api.post<AuthResponse>('/auth/google', { id_token: idToken });
};

export const signInWithApple = async () => {
  const credential = await AppleAuthentication.signInAsync({
    requestedScopes: [
      AppleAuthentication.AppleAuthenticationScope.FULL_NAME,
      AppleAuthentication.AppleAuthenticationScope.EMAIL,
    ],
  });
  return api.post<AuthResponse>('/auth/apple', {
    identity_token: credential.identityToken,
    full_name: credential.fullName?.givenName ?? null,
  });
};
```

Add to `.env`:
```
EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID=your-ios-client-id.apps.googleusercontent.com
```

### 4b. AuthContext — `contexts/AuthContext.tsx`

Expose the two new methods alongside existing `signIn` / `signUp`. No other changes.

```typescript
const authContext = {
  signIn,           // existing
  signUp,           // existing
  signOut,          // existing
  signInWithGoogle, // new
  signInWithApple,  // new
};
```

### 4c. OnboardingScreen — shared post-auth handler

Add this single handler. All three auth paths call it identically.

```typescript
const handleAuthSuccess = (token: string, isNewUser: boolean) => {
  storeToken(token);
  if (isNewUser) {
    navigation.navigate('Onboarding'); // existing color palette → Pinterest flow
  } else {
    navigation.navigate('Home');
  }
};

const handleGoogleSignIn = async () => {
  try {
    const { token, is_new_user } = await signInWithGoogle();
    handleAuthSuccess(token, is_new_user);
  } catch (e) {
    // handle cancellation / error
  }
};

const handleAppleSignIn = async () => {
  try {
    const { token, is_new_user } = await signInWithApple();
    handleAuthSuccess(token, is_new_user);
  } catch (e) {
    // handle cancellation / error
  }
};
```

### 4d. Auth screen layout

Replace the current Sign In / Create Account buttons with:

```
┌─────────────────────────────────┐
│         [Eura Orb]              │
│                                 │
│      Welcome to Eura            │
│   Your AI fashion stylist       │
│                                 │
│  [ Continue with Google ]       │
│  [ Continue with Apple  ]       │
│                                 │
│  ──────── or ────────           │
│                                 │
│  Email                          │
│  [________________________]     │
│  Password                       │
│  [________________________]     │
│                                 │
│  [ Create Account ]             │
│                                 │
│  Already have an account?       │
│  [ Log In ]                     │
└─────────────────────────────────┘
```

Apple's Human Interface Guidelines require the Apple Sign-In button to use the
official `AppleAuthentication.AppleAuthenticationButton` component — do not use
a custom button for Apple.

---

## 5. Files to Touch

| File | Change |
|------|--------|
| `api/routes/auth.py` | Add 2 endpoints only |
| `schema.sql` | Add 2 nullable columns |
| `OnboardingScreen.tsx` | Add social buttons + shared handler |
| `services/api/auth.service.ts` | Add 2 service functions + configure call |
| `contexts/AuthContext.tsx` | Expose 2 new auth methods |
| `app.json` | Add GoogleServices plist path + `usesAppleSignIn: true` |
| `.env` / `.env.example` | Add Google client ID + Apple client ID |
| `.gitignore` | Add `GoogleService-Info.plist` |
| `App.tsx` | Call `configureGoogleSignIn()` on startup |

**Do not touch:** `mira_controller.py`, existing login/register endpoints,
existing onboarding screens, existing `AuthContext` methods.

---

## 6. Tests

- [ ] Existing email/password register still works after migration
- [ ] Existing email/password login still works after migration
- [ ] Google sign-in: new user → routed to onboarding
- [ ] Google sign-in: returning user → routed to Home
- [ ] Apple sign-in: new user → routed to onboarding
- [ ] Apple sign-in: returning user → routed to Home
- [ ] Duplicate account merge: user with existing email signs in with Google →
      accounts linked, not duplicated, `google_id` column populated
- [ ] `google_id` and `apple_id` are NULL for all existing users (non-breaking migration)
- [ ] Google token verification failure returns 401, not 500
- [ ] Apple token verification failure returns 401, not 500
