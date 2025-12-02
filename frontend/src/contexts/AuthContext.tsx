/**
 * =============================================================================
 * MIRA AUTHENTICATION CONTEXT
 * =============================================================================
 * 
 * Provides authentication state and methods throughout the application.
 * 
 * Usage:
 * import { useAuthContext } from '@/contexts/AuthContext';
 * const { user, isAuthenticated, login, logout } = useAuthContext();
 * 
 * =============================================================================
 */

import React, { createContext, useContext, ReactNode } from 'react';
import { useAuth } from '../services/hooks/useApi';
import type { User, AuthResponse } from '../types/api.types';

interface AuthContextType {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  login: (email: string, password: string) => Promise<AuthResponse>;
  register: (email: string, password: string, name: string) => Promise<AuthResponse>;
  logout: () => Promise<void>;
  updateProfile: (data: Partial<Pick<User, 'name' | 'email'>>, avatar?: File) => Promise<User>;
  refetch: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const auth = useAuth();
  
  return (
    <AuthContext.Provider value={auth}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuthContext(): AuthContextType {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuthContext must be used within an AuthProvider');
  }
  return context;
}

export default AuthContext;
