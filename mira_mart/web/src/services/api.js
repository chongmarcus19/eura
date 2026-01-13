/**
 * API Service - handles all backend communication
 */

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:5001';

class ApiService {
  async getFeed(filters = {}) {
    const params = new URLSearchParams();
    
    if (filters.gaps?.length) {
      params.append('gaps', filters.gaps.join(','));
    }
    if (filters.brands?.length) {
      params.append('brands', filters.brands.join(','));
    }
    if (filters.uniqueOnly) {
      params.append('unique', 'true');
    }
    if (filters.maxPerGap) {
      params.append('max_per_gap', filters.maxPerGap);
    }
    
    const response = await fetch(`${API_BASE}/api/feed?${params}`);
    if (!response.ok) throw new Error('Failed to fetch feed');
    return response.json();
  }
  
  async getItem(productId) {
    const response = await fetch(`${API_BASE}/api/feed/item/${productId}`);
    if (!response.ok) throw new Error('Failed to fetch item');
    return response.json();
  }
  
  async getGaps() {
    const response = await fetch(`${API_BASE}/api/gaps`);
    if (!response.ok) throw new Error('Failed to fetch gaps');
    return response.json();
  }
}

export default new ApiService();
