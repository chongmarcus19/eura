/**
 * Main App Component
 * 
 * Item-first Mira Mart feed with filtering
 */

import React, { useState, useEffect } from 'react';
import FilterBar from './components/FilterBar';
import Feed from './components/Feed';
import ItemModal from './components/ItemModal';
import ApiService from './services/api';
import './App.css';

function App() {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filters, setFilters] = useState({
    gaps: [],
    brands: [],
    uniqueOnly: false
  });
  const [availableFilters, setAvailableFilters] = useState({
    gaps: [],
    brands: []
  });
  const [selectedItem, setSelectedItem] = useState(null);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [mode, setMode] = useState('gap');
  const [closetSize, setClosetSize] = useState(0);
  const [gapCount, setGapCount] = useState(0);
  const [overallScore, setOverallScore] = useState(0);
  
  // Load feed data
  useEffect(() => {
    // Extract token from URL or localStorage
    const urlParams = new URLSearchParams(window.location.search);
    const token = urlParams.get('token') || localStorage.getItem('mira_token');
    if (token) {
      ApiService.setAuthToken(token);
      localStorage.setItem('mira_token', token);
    }
    loadFeed();
  }, [filters]);
  
  const loadFeed = async () => {
    setLoading(true);
    try {
      const response = await ApiService.getFeed(filters);
      if (response.success && response.data) {
        setItems(response.data.items || []);
        setMode(response.data.mode || 'gap');
        setClosetSize(response.data.closet_size || 0);
        setGapCount(response.data.gap_count || 0);
        setOverallScore(response.data.overall_score || 0);
        // Keep old filter structure for now
        setAvailableFilters({
          gaps: [],
          brands: []
        });
      }
    } catch (error) {
      console.error('Failed to load feed:', error);
    } finally {
      setLoading(false);
    }
  };
  
  const handleFilterChange = (newFilters) => {
    setFilters(newFilters);
  };
  
  const handleItemLike = (productId, isLiked) => {
    console.log(`Item ${productId} ${isLiked ? 'liked' : 'unliked'}`);
    // TODO: Implement like tracking
  };
  
  const handleItemExpand = (item) => {
    setSelectedItem(item);
    setIsModalOpen(true);
  };
  
  const handleModalClose = () => {
    setIsModalOpen(false);
    setSelectedItem(null);
  };
  
  return (
    <div className="app">
      {/* Header */}
      <header className="app-header">
        <div className="header-content">
          <h1 className="logo">
            {mode === 'starter' ? 'Build Your Foundation' : 'Strengthen Your Wardrobe'}
          </h1>
          <p className="tagline">
            {mode === 'starter' 
              ? 'Add more items to your closet to unlock personalized recommendations'
              : `${gapCount} gaps found • Score: ${overallScore}/100`
            }
          </p>
        </div>
      </header>
      
      {/* Main Content */}
      <main className="app-main">
        <div className="container">
          {/* Filter Bar */}
          <FilterBar
            onFilterChange={handleFilterChange}
            availableGaps={availableFilters.gaps}
            availableBrands={availableFilters.brands}
          />
          
          {/* Feed Stats */}
          {!loading && (
            <div className="feed-stats">
              <span className="item-count">
                {items.length} {items.length === 1 ? 'item' : 'items'}
              </span>
            </div>
          )}
          
          {/* Item Feed */}
          <Feed
            items={items}
            loading={loading}
            onItemLike={handleItemLike}
            onItemExpand={handleItemExpand}
          />
        </div>
      </main>
      
      {/* Item Detail Modal */}
      <ItemModal
        item={selectedItem}
        isOpen={isModalOpen}
        onClose={handleModalClose}
      />
    </div>
  );
}

export default App;
