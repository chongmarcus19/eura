/**
 * Feed Component
 * 
 * Displays the scrollable item feed with loading/empty states
 */

import React from 'react';
import ItemCard from './ItemCard';
import './Feed.css';

const Feed = ({ items, loading, onItemLike, onItemExpand }) => {
  if (loading) {
    return (
      <div className="feed-loading">
        <div className="spinner"></div>
        <p>Loading amazing finds for you...</p>
      </div>
    );
  }
  
  if (!items || items.length === 0) {
    return (
      <div className="feed-empty">
        <div className="empty-icon">🔍</div>
        <h3>No items found</h3>
        <p>Try adjusting your filters to see more items</p>
      </div>
    );
  }
  
  return (
    <div className="feed-grid">
      {items.map((item) => (
        <ItemCard
          key={item.product_id}
          item={item}
          onLike={onItemLike}
          onExpand={onItemExpand}
        />
      ))}
    </div>
  );
};

export default Feed;
