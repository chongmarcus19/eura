/**
 * API Service - handles all backend communication
 */

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:5001';

class ApiService {
  constructor() {
    this.authToken = null;
  }

  setAuthToken(token) {
    this.authToken = token;
  }

  _headers() {
    const headers = { 'Content-Type': 'application/json' };
    if (this.authToken) {
      headers['Authorization'] = `Bearer ${this.authToken}`;
    }
    return headers;
  }

  async getFeed(filters = {}) {
    const params = new URLSearchParams();
    if (filters.maxPerGap) {
      params.append('max_per_gap', filters.maxPerGap);
    }
    
    const response = await fetch(`${API_BASE}/api/feed?${params}`, {
      headers: this._headers()
    });
    if (!response.ok) throw new Error('Failed to fetch feed');
    return response.json();
  }
  
  async getItem(productId) {
    const response = await fetch(`${API_BASE}/api/feed/item/${productId}`, {
      headers: this._headers()
    });
    if (!response.ok) throw new Error('Failed to fetch item');
    return response.json();
  }
  
  async getGaps() {
    const response = await fetch(`${API_BASE}/api/gaps`, {
      headers: this._headers()
    });
    if (!response.ok) throw new Error('Failed to fetch gaps');
    return response.json();
  }

  async getClosetCount() {
    const response = await fetch(`${API_BASE}/api/closet/count`, {
      headers: this._headers()
    });
    if (!response.ok) throw new Error('Failed to fetch closet count');
    return response.json();
  }
}

export default new ApiService();
