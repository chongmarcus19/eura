/**
 * ItemCard Component
 * 
 * Simplified card showing only:
 * - Image, brand, price
 * - Gap it fills
 * - Like/Buy actions
 * 
 * Compatibility and tags are HIDDEN (internal use only)
 */

import React, { useState } from 'react';
import './ItemCard.css';

const ItemCard = ({ item, onLike, onExpand }) => {
  const [isLiked, setIsLiked] = useState(false);
  
  const handleLike = (e) => {
    e.stopPropagation();
    setIsLiked(!isLiked);
    onLike?.(item.product_id, !isLiked);
  };
  
  const handleBuy = (e) => {
    e.stopPropagation();
    window.open(item.product_url, '_blank');
  };
  
  const handleCardClick = () => {
    onExpand?.(item);
  };
  
  return (
    <div className="item-card" onClick={handleCardClick}>
      {/* Image */}
      <div className="item-image-container">
        <img 
          src={item.image_url || 'https://via.placeholder.com/300x400/CCCCCC/666666?text=No+Image'} 
          alt={item.title}
          onError={(e) => e.target.src = 'https://via.placeholder.com/300x400/CCCCCC/666666?text=No+Image'}
        />
        <button 
          className={`like-button ${isLiked ? 'liked' : ''}`}
          onClick={handleLike}
        >
          {isLiked ? '❤️' : '🤍'}
        </button>
      </div>
      
      {/* Content */}
      <div className="item-content">
        {/* Brand */}
        <div className="item-brand">{item.brand}</div>
        
        {/* Title */}
        <h3 className="item-title">{item.title}</h3>
        
        {/* Price */}
        <div className="item-price">{item.price}</div>
        
        {/* Gap */}
        <div className="item-gap">
          <span className="gap-icon">🎯</span>
          <span className="gap-text">{item.gap_title}</span>
        </div>
        
        {/* Actions */}
        <div className="item-actions">
          <button className="btn btn-secondary btn-small" onClick={handleLike}>
            {isLiked ? 'Liked' : 'Like'}
          </button>
          <button className="btn btn-primary btn-small" onClick={handleBuy}>
            Buy
          </button>
        </div>
      </div>
    </div>
  );
};

export default ItemCard;
